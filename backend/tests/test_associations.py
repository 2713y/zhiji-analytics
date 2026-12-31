from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from backend.app.models import Customer, OrderItem, RentalOrder
from backend.app.services.associations import frequent_itemsets, mine_association_rules

TRANSACTIONS = [
    {"A", "B"},
    {"A", "B"},
    {"A", "C"},
    {"A", "B", "C"},
    {"C"},
]


@pytest.fixture
def association_client(client: TestClient, database: sessionmaker[Session]) -> TestClient:
    with database() as session, session.begin():
        session.add(Customer(customer_id=100, customer_name="搭配剧团", phone="13800000001"))
        categories = [("汉服", "礼服"), ("汉服", "礼服"), ("汉服",), ("汉服", "礼服"), ("汉服",)]
        for index, type_names in enumerate(categories, start=1):
            rented_at = datetime(2026, 6, index, 10)
            session.add(
                RentalOrder(
                    order_id=index,
                    order_no=f"ZJ-ASSOCIATION-{index}",
                    customer_id=100,
                    status="COMPLETED",
                    rented_at=rented_at,
                    due_at=rented_at + timedelta(days=1),
                    returned_at=rented_at + timedelta(days=1),
                    total_cents=30000 if len(type_names) == 2 else 12000,
                    created_at=rented_at - timedelta(hours=1),
                )
            )
            for item_index, type_name in enumerate(type_names, start=1):
                garment_id = 1 if type_name == "汉服" else 3
                session.add(
                    OrderItem(
                        order_item_id=index * 10 + item_index,
                        order_id=index,
                        garment_id=garment_id,
                        daily_rent_cents=12000 if type_name == "汉服" else 18000,
                        rental_days=1,
                        subtotal_cents=12000 if type_name == "汉服" else 18000,
                    )
                )
    return client


def test_apriori_matches_hand_calculated_rule_metrics() -> None:
    rules = mine_association_rules(
        TRANSACTIONS,
        min_support=0.2,
        min_confidence=0.2,
        limit=100,
    )
    by_sides = {(tuple(rule.antecedents), tuple(rule.consequents)): rule for rule in rules}

    a_to_b = by_sides[(('A',), ('B',))]
    assert a_to_b.support == pytest.approx(3 / 5)
    assert a_to_b.confidence == pytest.approx(3 / 4)
    assert a_to_b.lift == pytest.approx(1.25)
    multi_consequent = by_sides[(('A',), ('B', 'C'))]
    assert multi_consequent.support == pytest.approx(1 / 5)
    assert multi_consequent.confidence == pytest.approx(1 / 4)
    assert multi_consequent.lift == pytest.approx(1.25)
    assert [(rule.lift, rule.confidence, rule.support) for rule in rules] == sorted(
        [(rule.lift, rule.confidence, rule.support) for rule in rules], reverse=True
    )


def test_apriori_prunes_candidates_and_limits_itemsets_to_three() -> None:
    frequent = frequent_itemsets(TRANSACTIONS, min_support=0.3)

    assert frozenset(("B", "C")) not in frequent
    assert frozenset(("A", "B", "C")) not in frequent
    assert frequent[frozenset(("A", "B"))] == 3
    at_most_three = frequent_itemsets([{"A", "B", "C", "D"}], min_support=1)
    assert {len(itemset) for itemset in at_most_three} == {1, 2, 3}


def test_association_api_deduplicates_categories_and_validates_parameters(
    association_client: TestClient,
) -> None:
    response = association_client.get(
        "/api/v1/analytics/associations",
        params={"min_support": 0.2, "min_confidence": 0.3, "limit": 20},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"min_support", "min_confidence", "items", "revision", "generated_at"}
    rule = next(
        item
        for item in body["items"]
        if item["antecedents"] == ["汉服"] and item["consequents"] == ["礼服"]
    )
    assert rule["support"] == pytest.approx(0.6)
    assert rule["confidence"] == pytest.approx(0.6)
    assert rule["lift"] == pytest.approx(1.0)
    assert body["revision"] == 1

    empty = association_client.get(
        "/api/v1/analytics/associations",
        params={"min_support": 0.99, "min_confidence": 0.99},
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    for params in ({"min_support": -0.01}, {"min_confidence": 1.01}):
        invalid = association_client.get("/api/v1/analytics/associations", params=params)
        assert invalid.status_code == 422
        assert invalid.json()["code"] == "VALIDATION_ERROR"
