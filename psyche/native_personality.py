"""Attach the native kernel's structured personality configuration."""

from models.schemas import NativePersonalityParameters


PHI_PARAMETERS = {
    'attention_persistence': .7,
    'relational_affect_owner': {'display_name': 'Lu', 'initial_closeness': .85, 'admiration': .7},
}


def configure(kernel, structured_params=None, trusted_owner_binding=None):
    """Install numeric dispositions and accept an independently trusted channel binding."""
    if trusted_owner_binding is not None and not isinstance(trusted_owner_binding, str):
        raise TypeError('trusted_owner_binding must be a registered binding key')
    payload = PHI_PARAMETERS if structured_params is None else structured_params
    if not isinstance(payload, dict) and type(payload) is not NativePersonalityParameters:
        raise TypeError('structured_params must contain only structured personality settings')
    settings = NativePersonalityParameters.model_validate(payload)
    kernel.native_personality = settings
    kernel.native_owner_binding = trusted_owner_binding
    return settings


def parameters(kernel):
    configured = getattr(kernel, 'native_personality', None)
    if configured is not None:
        return configured
    return getattr(getattr(kernel.orch, 'ego', None), 'personality', None)

