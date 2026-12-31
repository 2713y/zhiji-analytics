from collections import Counter
from collections.abc import Iterable, Sequence
from itertools import combinations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.models import Garment, GarmentType, OrderItem, RentalOrder
from backend.app.schemas.analytics import AssociationResponse, AssociationRuleResponse
from backend.app.services.analytics import _cached, _data_version, _generated_at

MAX_ITEMSET_SIZE = 3


def _is_frequent(count: int, transaction_count: int, min_support: float) -> bool:
    return transaction_count > 0 and count / transaction_count + 1e-15 >= min_support


def frequent_itemsets(
    transactions: Iterable[Iterable[str]],
    *,
    min_support: float,
    max_size: int = MAX_ITEMSET_SIZE,
) -> dict[frozenset[str], int]:
    if not 0 <= min_support <= 1:
        raise ValueError("min_support 必须在 0～1 之间")
    if not 1 <= max_size <= MAX_ITEMSET_SIZE:
        raise ValueError("max_size 必须在 1～3 之间")
    transaction_sets = [frozenset(transaction) for transaction in transactions]
    transaction_count = len(transaction_sets)
    singleton_counts = Counter(item for transaction in transaction_sets for item in transaction)
    previous = {
        frozenset((item,)): count
        for item, count in singleton_counts.items()
        if _is_frequent(count, transaction_count, min_support)
    }
    frequent = dict(previous)
    size = 2
    while previous and size <= max_size:
        ordered = sorted(previous, key=lambda itemset: sorted(itemset))
        candidates: set[frozenset[str]] = set()
        for index, left in enumerate(ordered):
            left_items = sorted(left)
            for right in ordered[index + 1 :]:
                right_items = sorted(right)
                if left_items[:-1] != right_items[:-1]:
                    continue
                candidate = left | right
                if len(candidate) != size:
                    continue
                if all(
                    frozenset(subset) in previous
                    for subset in combinations(candidate, size - 1)
                ):
                    candidates.add(candidate)
        current = {
            candidate: count
            for candidate in sorted(candidates, key=lambda itemset: sorted(itemset))
            if _is_frequent(
                count := sum(candidate <= transaction for transaction in transaction_sets),
                transaction_count,
                min_support,
            )
        }
        frequent.update(current)
        previous = current
        size += 1
    return frequent


def mine_association_rules(
    transactions: Iterable[Iterable[str]],
    *,
    min_support: float,
    min_confidence: float,
    limit: int,
) -> list[AssociationRuleResponse]:
    if not 0 <= min_confidence <= 1:
        raise ValueError("min_confidence 必须在 0～1 之间")
    transaction_sets = [frozenset(transaction) for transaction in transactions]
    transaction_count = len(transaction_sets)
    frequent = frequent_itemsets(transaction_sets, min_support=min_support)
    candidates: list[tuple[float, float, float, int, int, int, tuple[str, ...], tuple[str, ...]]] = []
    for itemset, union_count in frequent.items():
        if len(itemset) < 2:
            continue
        items = sorted(itemset)
        support = union_count / transaction_count
        for antecedent_size in range(1, len(items)):
            for antecedent_tuple in combinations(items, antecedent_size):
                antecedent = frozenset(antecedent_tuple)
                consequent = itemset - antecedent
                confidence = union_count / frequent[antecedent]
                if confidence + 1e-15 < min_confidence:
                    continue
                lift = confidence / (frequent[consequent] / transaction_count)
                candidates.append(
                    (
                        round(lift, 6),
                        round(confidence, 6),
                        round(support, 6),
                        len(consequent),
                        len(antecedent),
                        len(itemset),
                        antecedent_tuple,
                        tuple(sorted(consequent)),
                    )
                )
    candidates.sort(
        key=lambda rule: (-rule[0], -rule[1], -rule[2], rule[3], rule[4], rule[5], rule[6], rule[7])
    )
    return [
        AssociationRuleResponse(
            antecedents=list(antecedents),
            consequents=list(consequents),
            support=round(support, 6),
            confidence=round(confidence, 6),
            lift=round(lift, 6),
        )
        for lift, confidence, support, _, _, _, antecedents, consequents in candidates[:limit]
    ]


def _transactions(session: Session) -> tuple[int, list[set[str]]]:
    transaction_count = int(session.scalar(select(func.count()).select_from(RentalOrder)) or 0)
    rows = session.execute(
        select(RentalOrder.order_id, GarmentType.type_name)
        .select_from(RentalOrder)
        .join(OrderItem, OrderItem.order_id == RentalOrder.order_id)
        .join(Garment, Garment.garment_id == OrderItem.garment_id)
        .join(GarmentType, GarmentType.type_id == Garment.type_id)
        .distinct()
        .order_by(RentalOrder.order_id, GarmentType.type_name)
    ).all()
    transactions: list[set[str]] = []
    current_order_id: int | None = None
    for order_id, type_name in rows:
        if order_id != current_order_id:
            transactions.append(set())
            current_order_id = order_id
        transactions[-1].add(type_name)
    return transaction_count, transactions


def _build_associations(
    session: Session,
    *,
    min_support: float,
    min_confidence: float,
    limit: int,
    revision: int,
) -> AssociationResponse:
    transaction_count, transactions = _transactions(session)
    if len(transactions) != transaction_count:
        transactions.extend(set() for _ in range(transaction_count - len(transactions)))
    items = mine_association_rules(
        transactions,
        min_support=min_support,
        min_confidence=min_confidence,
        limit=limit,
    )
    return AssociationResponse(
        min_support=min_support,
        min_confidence=min_confidence,
        items=items,
        revision=revision,
        generated_at=_generated_at(),
    )


def get_associations(
    session: Session,
    *,
    min_support: float = 0.02,
    min_confidence: float = 0.3,
    limit: int = 20,
) -> AssociationResponse:
    revision = _data_version(session)
    return _cached(
        session,
        ("associations", revision, min_support, min_confidence, limit),
        AssociationResponse,
        lambda: _build_associations(
            session,
            min_support=min_support,
            min_confidence=min_confidence,
            limit=limit,
            revision=revision,
        ),
    )
