"""Isolated, explicitly injected fault for replay experiments."""

from dataclasses import replace

from .core import Operation, Scenario
from .order_adapter import OrderAdapter


class MissingReconciliationAdapter(OrderAdapter):
    version = "1-fault-missing-reconciliation"

    def validate(self, scenario: Scenario) -> None:
        if scenario.faults != {"omit_reconciliation_event": True}:
            raise ValueError("unsupported fault configuration")
        super().validate(replace(scenario, faults={}, adapter_version="1"))

    def execute(self, operation: Operation, results):
        result = super().execute(operation, results)
        if operation.kind == "payment_callback" and result["outcome"] == "RECONCILIATION_REQUIRED":
            self.store.connection.execute(
                "DELETE FROM events WHERE id = (SELECT id FROM events WHERE event_type = 'PAYMENT_SUCCEEDED' "
                "AND outcome = 'RECONCILIATION_REQUIRED' ORDER BY rowid DESC LIMIT 1)"
            )
        return result
