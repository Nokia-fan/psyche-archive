"""Opt-in Windows AppContainer Python execution with an owned kill-on-close job.

Only the workspace gets modify access; the selected Python runtime gets read
and execute access. No network capabilities or host credentials are supplied.
System resources available to regular AppContainers are not hidden. This backend
must pass boundary probes before being advertised as available by the kernel.
"""
import ctypes as C
from ctypes import wintypes as W
import json
import hashlib
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import uuid


class SandboxUnavailable(RuntimeError):
    pass


class WindowsPythonSandbox:
    def __init__(self, resources):
        if os.name != 'nt':
            raise SandboxUnavailable('Windows AppContainer is required')
        resources.validate()
        self.resources = resources
        self.workspace = resources.paths['workspace']
        self.logs = resources.paths['logs']
        self.runtime = Path(sys.executable).resolve().parent
        self.name = 'psyche.sandbox.' + uuid.uuid4().hex
        self.record = self.logs / (self.name + '.json')
        self.sid = C.c_void_p()
        self.sid_text = None
        self.created = False
        self.granted = []
        self._lock = threading.RLock()
        self.kernel = C.WinDLL('kernel32', use_last_error=True)
        self.userenv = C.WinDLL('userenv', use_last_error=True)
        self.advapi = C.WinDLL('advapi32', use_last_error=True)
        self._configure_apis()
        self.logs.mkdir(parents=True, exist_ok=True)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.metadata = {'profile_name': self.name, 'workspace': str(self.workspace),
            'python_runtime_readonly': str(self.runtime), 'network_capabilities': [],
            'phase': 'creating', 'created_at': time.time(), 'owner_pid': os.getpid(),
            'scope': 'AppContainer plus job; runtime and standard Windows app resources remain readable'}
        self._save()
        try:
            self._reject_reparse_tree(self.workspace)
            self._reject_reparse_tree(self.runtime)
            hr = self.userenv.CreateAppContainerProfile(self.name, 'Psyche isolated Python',
                    'Owned temporary execution profile', None, 0, C.byref(self.sid))
            if hr < 0:
                raise SandboxUnavailable(f'CreateAppContainerProfile: 0x{hr & 0xffffffff:08x}')
            self.created = True
            string_sid = C.c_void_p()
            if not self.advapi.ConvertSidToStringSidW(self.sid, C.byref(string_sid)):
                raise C.WinError(C.get_last_error())
            try:
                self.sid_text = C.wstring_at(string_sid)
            finally:
                self.kernel.LocalFree(string_sid)
            self.metadata.update(sid=self.sid_text, phase='profile_created')
            self._save()
            for path, rights in ((self.runtime, 'RX'), (self.workspace, 'M')):
                # Record the intended grant first so interrupted setup is auditable.
                self.granted.append(path)
                self.metadata['granted_paths'] = [str(item) for item in self.granted]
                self._save()
                self._icacls(path, '/grant', f'*{self.sid_text}:(OI)(CI)({rights})')
            self.metadata['phase'] = 'ready'
            self._save()
        except Exception:
            self.close()
            raise

    def _configure_apis(self):
        k, u, a = self.kernel, self.userenv, self.advapi
        u.CreateAppContainerProfile.argtypes = [W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, C.c_void_p, W.DWORD, C.POINTER(C.c_void_p)]
        u.CreateAppContainerProfile.restype = C.c_long
        u.DeleteAppContainerProfile.argtypes = [W.LPCWSTR]
        u.DeleteAppContainerProfile.restype = C.c_long
        u.DeriveAppContainerSidFromAppContainerName.argtypes = [W.LPCWSTR, C.POINTER(C.c_void_p)]
        u.DeriveAppContainerSidFromAppContainerName.restype = C.c_long
        a.ConvertSidToStringSidW.argtypes = [C.c_void_p, C.POINTER(C.c_void_p)]
        a.ConvertSidToStringSidW.restype = W.BOOL
        a.FreeSid.argtypes = [C.c_void_p]
        a.FreeSid.restype = C.c_void_p
        k.LocalFree.argtypes = [C.c_void_p]
        k.LocalFree.restype = C.c_void_p
        for name, args, result in (
            ('CloseHandle', [W.HANDLE], W.BOOL),
            ('CreateJobObjectW', [C.c_void_p, W.LPCWSTR], W.HANDLE),
            ('SetInformationJobObject', [W.HANDLE, C.c_int, C.c_void_p, W.DWORD], W.BOOL),
            ('AssignProcessToJobObject', [W.HANDLE, W.HANDLE], W.BOOL),
            ('IsProcessInJob', [W.HANDLE, W.HANDLE, C.POINTER(W.BOOL)], W.BOOL),
            ('TerminateJobObject', [W.HANDLE, W.UINT], W.BOOL),
            ('TerminateProcess', [W.HANDLE, W.UINT], W.BOOL),
            ('ResumeThread', [W.HANDLE], W.DWORD),
            ('WaitForSingleObject', [W.HANDLE, W.DWORD], W.DWORD),
            ('GetExitCodeProcess', [W.HANDLE, C.POINTER(W.DWORD)], W.BOOL),
            ('QueryInformationJobObject', [W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.c_void_p], W.BOOL),
            ('InitializeProcThreadAttributeList', [C.c_void_p, W.DWORD, W.DWORD, C.POINTER(C.c_size_t)], W.BOOL),
            ('UpdateProcThreadAttribute', [C.c_void_p, W.DWORD, C.c_size_t, C.c_void_p, C.c_size_t, C.c_void_p, C.c_void_p], W.BOOL),
            ('DeleteProcThreadAttributeList', [C.c_void_p], None),
            ('CreateProcessW', [W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p, W.BOOL, W.DWORD, C.c_void_p, W.LPCWSTR, C.c_void_p, C.c_void_p], W.BOOL),
        ):
            function = getattr(k, name)
            function.argtypes, function.restype = args, result

    @staticmethod
    def _reject_reparse_tree(root):
        if root.resolve() != root:
            raise SandboxUnavailable('Sandbox ACL root must not be a reparse point')
        for parent, dirs, files in os.walk(root, followlinks=False):
            for name in dirs + files:
                path = Path(parent) / name
                if getattr(path.lstat(), 'st_file_attributes', 0) & 0x400:
                    raise SandboxUnavailable('Reparse point in ACL grant tree')

    @classmethod
    def recover_owned_profiles(cls, resources):
        """After kernel ownership is acquired, remove only recorded owned grants.

        The job handle is non-inheritable and kill-on-close; recovery never
        terminates a PID read from disk, which could have been reused.
        """
        if os.name != 'nt':
            return []
        resources.validate()
        recovered = []
        runtime = Path(sys.executable).resolve().parent
        for record in resources.paths['logs'].glob('psyche.sandbox.*.json'):
            if record.stat().st_size > 1024 * 1024 or record.resolve() != record:
                raise SandboxUnavailable('Invalid sandbox recovery record')
            data = json.loads(record.read_text(encoding='utf-8'))
            if data.get('phase') == 'cleaned':
                continue
            name = data.get('profile_name', '')
            if not re.fullmatch(r'psyche\.sandbox\.[0-9a-f]{32}', name) or record.name != name + '.json':
                raise SandboxUnavailable('Unowned sandbox profile in recovery record')
            if data.get('owner_pid') == os.getpid():
                raise SandboxUnavailable('Sandbox profile is still owned by this process')
            helper = cls.__new__(cls)
            helper.resources, helper.workspace, helper.logs = resources, resources.paths['workspace'], resources.paths['logs']
            helper.runtime, helper.name, helper.record = runtime, name, record
            helper._lock, helper.sid, helper.sid_text = threading.RLock(), C.c_void_p(), None
            helper.created, helper.granted, helper.metadata = True, [], data
            helper.kernel, helper.userenv, helper.advapi = C.WinDLL('kernel32', use_last_error=True), C.WinDLL('userenv', use_last_error=True), C.WinDLL('advapi32', use_last_error=True)
            helper._configure_apis()
            if helper.userenv.DeriveAppContainerSidFromAppContainerName(name, C.byref(helper.sid)) < 0:
                raise SandboxUnavailable('Cannot derive owned recovery SID')
            text = C.c_void_p()
            if not helper.advapi.ConvertSidToStringSidW(helper.sid, C.byref(text)):
                helper.advapi.FreeSid(helper.sid)
                raise C.WinError(C.get_last_error())
            try:
                helper.sid_text = C.wstring_at(text)
            finally:
                helper.kernel.LocalFree(text)
            try:
                if data.get('sid') not in (None, helper.sid_text):
                    raise SandboxUnavailable('Sandbox recovery SID mismatch')
                for value in data.get('granted_paths', []):
                    path = Path(value)
                    snapshot = path.parent == helper.logs and re.fullmatch(r'sandbox-source-[0-9a-f]{32}\.py', path.name)
                    if path.resolve() != path or path not in (runtime, helper.workspace) and not snapshot:
                        raise SandboxUnavailable('Recovery grant points outside owned resources')
                    helper.granted.append(path)
                helper.metadata['recovered_by_pid'] = os.getpid()
                helper.close()
                recovered.append(name)
            except Exception:
                if helper.sid:
                    helper.advapi.FreeSid(helper.sid)
                    helper.sid = C.c_void_p()
                raise
        return recovered

    def _save(self):
        self.record.write_text(json.dumps(self.metadata, ensure_ascii=False, indent=2), encoding='utf-8')

    @staticmethod
    def _icacls(path, *args):
        result = subprocess.run(['icacls.exe', str(path), *args, '/Q'],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise SandboxUnavailable('Owned AppContainer ACL operation failed: ' + str(result.returncode))

    def run(self, script_path, arguments=(), *, timeout_sec=15, cancel=None, expected_sha256=None):
        with self._lock:
            self.resources.validate()
            if not self.created or self.metadata['phase'] != 'ready':
                raise SandboxUnavailable('Sandbox is not ready')
            path = Path(script_path)
            path = (path if path.is_absolute() else self.workspace / path).resolve()
            if not path.is_relative_to(self.workspace) or not path.is_file() or path.suffix.lower() != '.py':
                raise ValueError('A Python script inside the workspace is required')
            if not isinstance(arguments, (list, tuple)) or len(arguments) > 20 or any(not isinstance(x, str) or len(x) > 1000 for x in arguments):
                raise ValueError('Invalid script arguments')
            if not math.isfinite(float(timeout_sec)):
                raise ValueError('Finite timeout required')
            if cancel and cancel.is_set():
                return {'status': 'cancelled', 'exit_code': None, 'stdout': '', 'stderr': '', 'executed': False}
            if path.stat().st_size > 1024 * 1024:
                raise ValueError('Script exceeds one MiB')
            with path.open('rb') as source:
                data = source.read(1024 * 1024 + 1)
            if len(data) > 1024 * 1024:
                raise ValueError('Script exceeds one MiB')
            digest = hashlib.sha256(data).hexdigest()
            if expected_sha256 is not None and digest != expected_sha256:
                return {'status': 'blocked', 'exit_code': None, 'stdout': '', 'stderr': '',
                        'executed': False, 'error': 'script_changed_before_snapshot'}
            snapshot = self.logs / ('sandbox-source-' + uuid.uuid4().hex + '.py')
            snapshot.write_bytes(data)
            self.granted.append(snapshot)
            self.metadata.setdefault('script_snapshots', []).append({'source': str(path),
                'snapshot': str(snapshot), 'sha256': digest})
            self.metadata['granted_paths'] = [str(item) for item in self.granted]
            self._save()
            self._icacls(snapshot, '/grant', f'*{self.sid_text}:(R)')
            result = self._launch(snapshot, list(arguments), min(60.0, max(0.1, float(timeout_sec))), cancel,
                                  source_path=path)
            return {**result, 'source_script': str(path), 'script_sha256': hashlib.sha256(data).hexdigest()}

    def _verify_child_token(self, process):
        a, k = self.advapi, self.kernel
        a.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, C.POINTER(W.HANDLE)]
        a.OpenProcessToken.restype = W.BOOL
        a.GetTokenInformation.argtypes = [W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD)]
        a.GetTokenInformation.restype = W.BOOL
        token = W.HANDLE()
        if not a.OpenProcessToken(process, 8, C.byref(token)):
            raise C.WinError(C.get_last_error())
        try:
            value, length = W.DWORD(), W.DWORD()
            if not a.GetTokenInformation(token, 29, C.byref(value), C.sizeof(value), C.byref(length)) or value.value != 1:
                raise SandboxUnavailable('Child did not receive an AppContainer token')
            a.GetTokenInformation(token, 31, None, 0, C.byref(length))
            buffer = C.create_string_buffer(length.value)
            if not a.GetTokenInformation(token, 31, buffer, length, C.byref(length)):
                raise C.WinError(C.get_last_error())
            sid = C.cast(buffer, C.POINTER(C.c_void_p))[0]
            text = C.c_void_p()
            if not a.ConvertSidToStringSidW(sid, C.byref(text)):
                raise C.WinError(C.get_last_error())
            try:
                if C.wstring_at(text) != self.sid_text:
                    raise SandboxUnavailable('Child AppContainer SID does not match its owner')
            finally:
                k.LocalFree(text)
        finally:
            k.CloseHandle(token)

    def _workspace_over_limit(self):
        size, count = 0, 0
        for parent, dirs, files in os.walk(self.workspace, followlinks=False):
            dirs[:] = [name for name in dirs if not (getattr((Path(parent) / name).lstat(), 'st_file_attributes', 0) & 0x400)]
            count += len(dirs) + len(files)
            if count > 2000:
                return True
            for name in files:
                size += (Path(parent) / name).lstat().st_size
                if size > 32 * 1024 * 1024:
                    return True
        return False

    def _launch(self, script, arguments, timeout, cancel, *, source_path):
        import msvcrt

        class STARTUPINFO(C.Structure):
            _fields_ = [('cb', W.DWORD), ('lpReserved', W.LPWSTR), ('lpDesktop', W.LPWSTR), ('lpTitle', W.LPWSTR),
                ('dwX', W.DWORD), ('dwY', W.DWORD), ('dwXSize', W.DWORD), ('dwYSize', W.DWORD),
                ('dwXCountChars', W.DWORD), ('dwYCountChars', W.DWORD), ('dwFillAttribute', W.DWORD),
                ('dwFlags', W.DWORD), ('wShowWindow', W.WORD), ('cbReserved2', W.WORD), ('lpReserved2', C.c_void_p),
                ('hStdInput', W.HANDLE), ('hStdOutput', W.HANDLE), ('hStdError', W.HANDLE)]
        class STARTUPINFOEX(C.Structure):
            _fields_ = [('StartupInfo', STARTUPINFO), ('lpAttributeList', C.c_void_p)]
        class PROCESSINFO(C.Structure):
            _fields_ = [('hProcess', W.HANDLE), ('hThread', W.HANDLE), ('dwProcessId', W.DWORD), ('dwThreadId', W.DWORD)]
        class SECURITYCAPS(C.Structure):
            _fields_ = [('AppContainerSid', C.c_void_p), ('Capabilities', C.c_void_p), ('CapabilityCount', W.DWORD), ('Reserved', W.DWORD)]
        class BASICLIMIT(C.Structure):
            _fields_ = [('PerProcessUserTimeLimit', C.c_longlong), ('PerJobUserTimeLimit', C.c_longlong),
                ('LimitFlags', W.DWORD), ('MinimumWorkingSetSize', C.c_size_t), ('MaximumWorkingSetSize', C.c_size_t),
                ('ActiveProcessLimit', W.DWORD), ('Affinity', C.c_size_t), ('PriorityClass', W.DWORD), ('SchedulingClass', W.DWORD)]
        class EXTENDEDLIMIT(C.Structure):
            _fields_ = [('BasicLimitInformation', BASICLIMIT), ('IoInfo', C.c_ulonglong * 6),
                ('ProcessMemoryLimit', C.c_size_t), ('JobMemoryLimit', C.c_size_t),
                ('PeakProcessMemoryUsed', C.c_size_t), ('PeakJobMemoryUsed', C.c_size_t)]
        class ACCOUNTING(C.Structure):
            _fields_ = [('times', C.c_longlong * 4), ('TotalPageFaultCount', W.DWORD),
                        ('TotalProcesses', W.DWORD), ('ActiveProcesses', W.DWORD), ('TotalTerminatedProcesses', W.DWORD)]

        token = uuid.uuid4().hex
        out_path, err_path = self.logs / (token + '.stdout'), self.logs / (token + '.stderr')
        k = self.kernel
        job = k.CreateJobObjectW(None, None)
        if not job:
            raise C.WinError(C.get_last_error())
        limits = EXTENDEDLIMIT()
        limits.BasicLimitInformation.LimitFlags = 0x2000 | 0x100 | 0x200 | 0x8
        limits.BasicLimitInformation.ActiveProcessLimit = 2
        limits.ProcessMemoryLimit = 256 * 1024 * 1024
        limits.JobMemoryLimit = 384 * 1024 * 1024
        info = PROCESSINFO()
        attribute_buffer = None
        initialized = False
        started = time.monotonic()
        outcome = 'unknown'
        exit_code = W.DWORD(259)
        try:
            if not k.SetInformationJobObject(job, 9, C.byref(limits), C.sizeof(limits)):
                raise C.WinError(C.get_last_error())
            with open(os.devnull, 'rb') as stdin, out_path.open('wb') as stdout, err_path.open('wb') as stderr:
                handles = [msvcrt.get_osfhandle(item.fileno()) for item in (stdin, stdout, stderr)]
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                size = C.c_size_t()
                k.InitializeProcThreadAttributeList(None, 3, 0, C.byref(size))
                attribute_buffer = C.create_string_buffer(size.value)
                if not k.InitializeProcThreadAttributeList(attribute_buffer, 3, 0, C.byref(size)):
                    raise C.WinError(C.get_last_error())
                initialized = True
                caps = SECURITYCAPS(self.sid, None, 0, 0)
                inherit_list = (W.HANDLE * 3)(*handles)
                job_list = (W.HANDLE * 1)(job)
                for attribute, value in ((0x20009, caps), (0x20002, inherit_list), (0x2000D, job_list)):
                    if not k.UpdateProcThreadAttribute(attribute_buffer, 0, attribute, C.byref(value), C.sizeof(value), None, None):
                        raise C.WinError(C.get_last_error())
                startup = STARTUPINFOEX()
                startup.StartupInfo.cb = C.sizeof(startup)
                startup.StartupInfo.dwFlags = 0x100 | 1
                startup.StartupInfo.hStdInput, startup.StartupInfo.hStdOutput, startup.StartupInfo.hStdError = handles
                startup.lpAttributeList = C.cast(attribute_buffer, C.c_void_p)
                safe_names = ('SystemRoot', 'WINDIR', 'SystemDrive', 'OS', 'COMSPEC',
                    'ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432', 'CommonProgramFiles',
                    'CommonProgramFiles(x86)', 'CommonProgramW6432', 'ALLUSERSPROFILE', 'PUBLIC',
                    'APPDATA', 'LOCALAPPDATA', 'USERPROFILE')
                environment = {name: os.environ[name] for name in safe_names if name in os.environ}
                environment.update({'SystemRoot': os.environ.get('SystemRoot', r'C:\Windows'),
                    'WINDIR': os.environ.get('WINDIR', r'C:\Windows'), 'PYTHONIOENCODING': 'utf-8',
                    'TEMP': str(self.workspace), 'TMP': str(self.workspace),
                    'PATH': str(self.runtime) + ';' + os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32')})
                env_block = C.create_unicode_buffer('\0'.join(k + '=' + v for k, v in sorted(environment.items())) + '\0\0')
                # Read only the pinned snapshot, while preserving the ordinary
                # script identity used by pathlib(__file__) and tracebacks.
                # The bootstrap itself is constant host code, never model text.
                bootstrap = ('import sys; from pathlib import Path; '
                    'snapshot,source=sys.argv[1:3]; sys.argv=sys.argv[2:]; '
                    'sys.path.insert(0,str(Path(source).parent)); '
                    'exec(compile(Path(snapshot).read_bytes(),source,"exec"),'
                    '{"__name__":"__main__","__file__":source,"__package__":None,'
                    '"__cached__":None,"__spec__":None})')
                command = C.create_unicode_buffer(subprocess.list2cmdline([
                    sys.executable, '-I', '-B', '-X', 'utf8', '-c', bootstrap,
                    str(script), str(source_path), *arguments]))
                flags = 0x80000 | 0x400 | 0x08000000 | 4
                if not k.CreateProcessW(sys.executable, command, None, None, True, flags,
                        env_block, str(self.workspace), C.byref(startup), C.byref(info)):
                    raise C.WinError(C.get_last_error())
                self.metadata.update(phase='running', pid=info.dwProcessId, script=str(script))
                self._save()
                self._verify_child_token(info.hProcess)
                in_job = W.BOOL()
                if not k.IsProcessInJob(info.hProcess, job, C.byref(in_job)) or not in_job.value:
                    raise SandboxUnavailable('Child was not placed in the owned job at creation')
                if k.ResumeThread(info.hThread) == 0xffffffff:
                    raise C.WinError(C.get_last_error())
                while True:
                    waited = k.WaitForSingleObject(info.hProcess, 100)
                    if waited == 0:
                        outcome = 'exited'
                        break
                    if waited == 0xffffffff:
                        raise C.WinError(C.get_last_error())
                    if (cancel and cancel.is_set()) or time.monotonic() - started >= timeout:
                        outcome = 'cancelled' if cancel and cancel.is_set() else 'timeout'
                        k.TerminateJobObject(job, 1460)
                        k.WaitForSingleObject(info.hProcess, 5000)
                        break
                    if out_path.stat().st_size + err_path.stat().st_size > 2 * 1024 * 1024:
                        outcome = 'output_limit'
                        k.TerminateJobObject(job, 1)
                        k.WaitForSingleObject(info.hProcess, 5000)
                        break
                    if self._workspace_over_limit():
                        outcome = 'workspace_limit'
                        k.TerminateJobObject(job, 1)
                        k.WaitForSingleObject(info.hProcess, 5000)
                        break
                if out_path.stat().st_size + err_path.stat().st_size > 2 * 1024 * 1024:
                    outcome = 'output_limit'
                if self._workspace_over_limit():
                    outcome = 'workspace_limit'
                k.GetExitCodeProcess(info.hProcess, C.byref(exit_code))
                # A parent exiting successfully must not leave owned descendants.
                k.TerminateJobObject(job, 0)
                accounting = ACCOUNTING()
                cleanup_deadline = time.monotonic() + 5
                while True:
                    if not k.QueryInformationJobObject(job, 1, C.byref(accounting), C.sizeof(accounting), None):
                        raise C.WinError(C.get_last_error())
                    if accounting.ActiveProcesses == 0:
                        break
                    if time.monotonic() >= cleanup_deadline:
                        raise SandboxUnavailable('Owned job still has active processes')
                    time.sleep(0.02)
                for handle in handles:
                    os.set_handle_inheritable(handle, False)
            with out_path.open('rb') as out, err_path.open('rb') as err:
                output, error = out.read(131072), err.read(131072)
            return {'status': 'success' if outcome == 'exited' and exit_code.value == 0 else outcome if outcome != 'exited' else 'failed',
                'exit_code': exit_code.value, 'stdout': output.decode('utf-8', 'replace'),
                'stderr': error.decode('utf-8', 'replace'),
                'duration_sec': time.monotonic() - started, 'pid': info.dwProcessId,
                'sandbox': 'windows_appcontainer', 'network_capabilities': [],
                'kill_on_job_close': True, 'profile_sid': self.sid_text,
                'token_verified_by_host': True, 'active_processes_after_cleanup': accounting.ActiveProcesses,
                'output_truncated': out_path.stat().st_size > 131072 or err_path.stat().st_size > 131072}
        finally:
            k.TerminateJobObject(job, 1)
            if info.hProcess:
                # Covers failures while the owned child is still suspended
                # and has not yet been assigned to the job.
                k.TerminateProcess(info.hProcess, 1)
                k.WaitForSingleObject(info.hProcess, 5000)
            for handle in (info.hThread, info.hProcess, job):
                if handle:
                    k.CloseHandle(handle)
            if initialized:
                k.DeleteProcThreadAttributeList(attribute_buffer)
            self.metadata['phase'] = 'ready'
            self._save()

    def close(self):
        with self._lock:
            self._close_locked()

    def _close_locked(self):
        if not self.created and not self.granted and self.metadata.get('phase') == 'cleaned':
            return
        errors = []
        for path in reversed(self.granted):
            try:
                self._icacls(path, '/remove:g', '*' + self.sid_text)
            except Exception as exc:
                errors.append(type(exc).__name__)
        if not errors:
            self.granted = []
        if self.created and not errors:
            hr = self.userenv.DeleteAppContainerProfile(self.name)
            if hr < 0 and hr & 0xffffffff != 0x80070002:
                errors.append(f'DeleteAppContainerProfile:0x{hr & 0xffffffff:08x}')
            else:
                self.created = False
        if self.sid and not self.created:
            self.advapi.FreeSid(self.sid)
            self.sid = C.c_void_p()
        self.metadata.update(phase='cleanup_failed' if errors else 'cleaned', cleanup_errors=errors)
        self.metadata['grants_removed'] = not errors
        self._save()
        if errors:
            raise SandboxUnavailable('Owned sandbox cleanup incomplete: ' + ','.join(errors))
