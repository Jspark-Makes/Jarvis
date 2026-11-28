"""Typed exceptions for failures that callers can classify and recover from."""


class JarvisError(RuntimeError):
    """Base exception for expected JARVIS application failures."""


class ConfigError(JarvisError):
    """Configuration is missing, malformed, or unusable."""


class PluginError(JarvisError):
    """A plugin failed validation or execution."""


class AudioDeviceError(JarvisError):
    """An audio input or output device is unavailable."""


class ExternalServiceError(JarvisError):
    """An external API or service could not be reached or accepted a request."""
