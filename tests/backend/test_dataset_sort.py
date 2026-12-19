from __future__ import annotations

import pytest


@pytest.mark.parametrize("sort_by", ["code", "name", "issuer", "market", "days"])
@pytest.mark.parametrize("sort_dir", ["asc", "desc"])
def test_dataset_bonds_accepts_whitelisted_sorts_and_sorts_globally(client, auth, sort_by, sort_dir):
    full = client.get(
        f"/api/dataset/bonds?page=1&page_size=200&sort_by={sort_by}&sort_dir={sort_dir}",
        headers=auth,
    )
    assert full.status_code == 200, full.text
    all_items = full.json()["items"]
    assert len(all_items) >= 2

    page1 = client.get(
        f"/api/dataset/bonds?page=1&page_size=5&sort_by={sort_by}&sort_dir={sort_dir}",
        headers=auth,
    )
    page2 = client.get(
        f"/api/dataset/bonds?page=2&page_size=5&sort_by={sort_by}&sort_dir={sort_dir}",
        headers=auth,
    )
    assert page1.status_code == 200 and page2.status_code == 200
    combined_ids = [item["id"] for item in page1.json()["items"] + page2.json()["items"]]
    expected_ids = [item["id"] for item in all_items[: len(combined_ids)]]
    assert combined_ids == expected_ids


def test_dataset_bonds_rejects_invalid_sort_params(client, auth):
    bad_col = client.get("/api/dataset/bonds?sort_by=drop_table", headers=auth)
    assert bad_col.status_code == 422

    bad_dir = client.get("/api/dataset/bonds?sort_by=code&sort_dir=sideways", headers=auth)
    assert bad_dir.status_code == 422
