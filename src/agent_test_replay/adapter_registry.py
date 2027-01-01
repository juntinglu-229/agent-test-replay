"""Application wiring for the two locally supported targets."""

from .core import Scenario
from .document_adapter import DocumentAdapter, StaleWriteDocumentAdapter
from .fault_adapter import MissingReconciliationAdapter
from .order_adapter import OrderAdapter
from .http_contract import HTTP_ADAPTER_VERSION, HTTPContractAdapter


ADAPTERS = {
    (OrderAdapter.target_id, OrderAdapter.version): OrderAdapter,
    (OrderAdapter.target_id, MissingReconciliationAdapter.version): MissingReconciliationAdapter,
    (DocumentAdapter.target_id, DocumentAdapter.version): DocumentAdapter,
    (DocumentAdapter.target_id, StaleWriteDocumentAdapter.version): StaleWriteDocumentAdapter,
}


def adapter_for(scenario: Scenario):
    if scenario.adapter_version == HTTP_ADAPTER_VERSION and scenario.target_id.startswith("http-"):
        return HTTPContractAdapter(scenario.target_id)
    factory = ADAPTERS.get((scenario.target_id, scenario.adapter_version))
    if factory is None:
        raise ValueError("unknown target or adapter version")
    return factory()
