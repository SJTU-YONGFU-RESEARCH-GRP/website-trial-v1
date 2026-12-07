"""Resolve the routed 9T folded sequential layout for a DOE access-track phase."""
def attempt(phase):
    return {0:'phase0-attempt-1',1:'attempt-4'}[phase]


def platform_folder(phase):
    return {0:'platform-layouts-phase0',1:'platform-layouts'}[phase]
