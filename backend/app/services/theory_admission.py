"""Only an explicitly verified observation may enter production or scoring."""

def analysis_is_evaluable(payload):
    return payload.get("analysis_status") == "evaluable"
