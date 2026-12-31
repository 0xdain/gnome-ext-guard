"""Domain exceptions with stable CLI exit codes."""


class GuardError(Exception):
    """An expected error that should be shown to the user without a traceback."""

    exit_code = 2


class PreflightError(GuardError):
    """A required tool, session, or input was unavailable before changes were made."""


class StateError(GuardError):
    """Local guard state, a snapshot, or persistence failed."""


class RestoreError(GuardError):
    """Restore failed after it began changing desktop state."""

    exit_code = 1
