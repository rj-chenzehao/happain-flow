"""The asset catalog uses the Gateway's dedicated filesystem worker."""

import threading

import pytest

from app.gateway.asset_library import AssetLibrary
from app.gateway.routers.assets import storage


@pytest.mark.asyncio
async def test_asset_write_and_catalog_read_run_off_loop(tmp_path, monkeypatch):
    main_thread = threading.get_ident()
    store = AssetLibrary(tmp_path)
    observed = []
    transaction = store.transaction

    def checked_transaction(*, write=False):
        observed.append(threading.get_ident())
        return transaction(write=write)

    monkeypatch.setattr(store, "transaction", checked_transaction)
    await storage(store.folder, "", "Designs", write=True)
    catalog = await storage(store.list, "", "", False, 0)
    assert catalog["items"][0]["name"] == "Designs"
    assert len(observed) == 2 and main_thread not in observed
