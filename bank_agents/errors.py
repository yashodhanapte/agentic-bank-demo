"""Custom exceptions. Each failure mode gets its own type so callers can react differently."""


class AgentError(Exception):
    """Base class for agent-level failures."""


class StepLimitExceeded(AgentError):
    """The model was still asking for tools when the step limit ran out."""


class TokenBudgetExceeded(AgentError):
    """The run used more tokens than its budget allows."""


class ResponseTruncated(AgentError):
    """The model hit max_tokens, so its answer (or tool call) may be incomplete."""


class ModelCallError(AgentError):
    """The call to the model API failed (after the SDK's own retries)."""


class InputRejected(AgentError):
    """The customer's message failed the boundary checks, before any model was called.

    Messages are fixed sentences that never repeat the input.
    """


class ToolServerError(Exception):
    """An MCP server reported an error for a tool call.

    The server's own error text is deliberately NOT kept: it can echo input values or
    expose internals. Details belong in the server's logs, not in the model's context.
    """


class ToolDenied(Exception):
    """Our own authorisation or confirmation rules refused a tool call.

    Messages must be safe to show to the model: fixed sentences, never input values. The
    call is not retried, and the tool behind it is never reached.
    """


class ToolInputError(ValueError):
    """The model sent tool input that failed validation.

    Messages must never contain the offending value, only the field name and the rule,
    so they are safe to show to the model and to write to logs.
    """
