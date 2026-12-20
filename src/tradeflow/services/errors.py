from __future__ import annotations


class TradeFlowError(Exception):
    """Base class for business errors surfaced to API users."""

    status_code = 400

    def __init__(self, message: str, code: str = "BUSINESS_RULE"):
        super().__init__(message)
        self.message = message
        self.code = code


class NotFoundError(TradeFlowError):
    status_code = 404

    def __init__(self, entity: str, key: object):
        super().__init__(f"{entity} {key!r} not found", code="NOT_FOUND")


class ConflictError(TradeFlowError):
    status_code = 409

    def __init__(self, message: str):
        super().__init__(message, code="CONFLICT")


class BusinessRuleError(TradeFlowError):
    status_code = 422
