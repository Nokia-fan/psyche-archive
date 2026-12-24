"""Explicit isolated assembly of the existing kernel; no alternate mock kernel.

This isolates managed resources, not arbitrary host shell commands. Shell access
must be opted into separately and is not an operating-system sandbox.
"""
from dataclasses import dataclass, fields
import json
import uuid
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from config import DynamicHyperparams, LLMConfig, RunMode
from psyche_acceptance.checker import resolve_isolated_resources, resolve_run_root


@dataclass(frozen=True)
class RuntimeResources:
    run_root: Path
    paths: Mapping
    instance_id: str
    allow_shell: bool = False

    @classmethod
    def resolve(cls, run_root, *, instance_id, resource_paths=None, allow_shell=False):
        if not isinstance(instance_id, str) or not instance_id.strip():
            raise ValueError('An explicit instance_id is required')
        root = resolve_run_root(run_root)
        paths = resolve_isolated_resources(str(root), resource_paths=resource_paths)
        resources = cls(root, MappingProxyType(paths), instance_id, allow_shell)
        resources.validate()
        return resources

    def validate(self):
        effective = resolve_isolated_resources(str(self.run_root), resource_paths=self.paths)
        if effective != dict(self.paths):
            raise PermissionError('Runtime resource configuration changed after resolution')
        # A junction introduced after initial resolution must not redirect writes.
        for path in self.paths.values():
            if path.resolve() != path:
                raise PermissionError('Runtime resource path changed after resolution')

    def prepare(self):
        self.validate()
        for key, path in self.paths.items():
            (path.parent if key in ('db', 'state', 'matrix', 'config') else path).mkdir(parents=True, exist_ok=True)
        self.validate()

    def manifest(self):
        return {'instance_id': self.instance_id,
                'resources': {key: str(value) for key, value in self.paths.items()},
                'shell_enabled': self.allow_shell,
                'scope': 'managed resource isolation; host shell is not sandboxed'}


def assemble_isolated_api(run_root, *, instance_id, resource_paths=None,
                          allow_shell=False, auto_load=True, device_registry=None):
    resources = RuntimeResources.resolve(run_root, instance_id=instance_id,
        resource_paths=resource_paths, allow_shell=allow_shell)
    # Missing/invalid configuration fails before construction or resource writes.
    data = json.loads(resources.paths['config'].read_text(encoding='utf-8-sig'))
    llm_data = dict(data.get('llm', {}))
    if 'run_mode' not in llm_data:
        raise ValueError('Isolated configuration must explicitly select llm.run_mode')
    llm_data['run_mode'] = RunMode(llm_data['run_mode'])
    llm_keys = {field.name for field in fields(LLMConfig)}
    dynamics_keys = {field.name for field in fields(DynamicHyperparams)}
    llm = LLMConfig(**{key: value for key, value in llm_data.items() if key in llm_keys})
    dynamics = DynamicHyperparams(**{key: value for key, value in data.get('dynamics', {}).items() if key in dynamics_keys})
    if dynamics.enable_python_sandbox and allow_shell:
        raise ValueError('AppContainer mode cannot also grant unrestricted host shell access')
    resources.prepare()
    from psyche.runtime_lease import RuntimeLease
    lease = RuntimeLease(resources.run_root, resources.paths['logs'], resources.instance_id)
    from devices import DeviceRegistry
    from orchestrator import Orchestrator
    from api import PsycheAgentAPI
    # Empty registry is intentional: isolated tests do not inherit live QQ env.
    registry = device_registry if device_registry is not None else DeviceRegistry()
    try:
        orch = Orchestrator(dyn_params=dynamics, llm_config=llm,
            auto_load=auto_load, device_registry=registry, runtime_resources=resources)
        orch.runtime_lease = lease
    except Exception:
        lease.close()
        raise
    try:
        api = PsycheAgentAPI(config_path=str(resources.paths['config']),
            state_path=str(resources.paths['state']), orchestrator=orch)
        resources.validate()
        recovered_profiles = []
        if list(resources.paths['logs'].glob('psyche.sandbox.*.json')):
            from psyche.windows_sandbox import WindowsPythonSandbox
            recovered_profiles = WindowsPythonSandbox.recover_owned_profiles(resources)
        if dynamics.enable_python_sandbox:
            from psyche.windows_sandbox import WindowsPythonSandbox
            orch.tools.python_sandbox = WindowsPythonSandbox(resources)
        manifest = resources.manifest()
        manifest['recovered_sandbox_profiles'] = recovered_profiles
        if orch.tools.python_sandbox is not None:
            manifest['execution_sandbox'] = dict(orch.tools.python_sandbox.metadata)
        local_embedder = getattr(orch.embedder, 'fallback', orch.embedder)
        manifest['auxiliary_resources'] = {
            'distributional_lexicon': str(Path(local_embedder.lexicon.lexicon_path).resolve())}
        manifest['actual_bindings'] = {
            'db': str(Path(orch.db.db_path).resolve()),
            'state': str(Path(orch.state_file).resolve()),
            'matrix': str(Path(orch.id_engine.matrix_path).resolve()),
            'config': str(Path(api.config_path).resolve()),
            'workspace': str(Path(orch.tools.workspace_root).resolve()),
            'skills': str(Path(orch.skill_loader.workspace_root).resolve()),
            'outbound': str(Path(orch.agy_hub.tasks_file).resolve().parent),
        }
        for key, actual in manifest['actual_bindings'].items():
            if actual != str(resources.paths[key]):
                raise RuntimeError('Kernel binding mismatch: ' + key)
        manifest_path = resources.paths['logs'] / 'resource-manifest.json'
        if manifest_path.exists():
            manifest_path = resources.paths['logs'] / ('resource-manifest-' + uuid.uuid4().hex + '.json')
        with manifest_path.open('x', encoding='utf-8') as out:
            json.dump(manifest, out, ensure_ascii=False, indent=2)
        return api
    except Exception:
        orch.close()
        raise
