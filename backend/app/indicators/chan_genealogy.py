"""Evidence-only relationships between recursively confirmed movements and points."""
import json


def reconcile_upper_centers(levels):
    """Verify a proposed upgrade against a separately completed F2 partition.

    Equal prices alone are insufficient: require identical constituent units
    and the frozen formation range. An alternative partition remains unresolved.
    """
    for i, row in enumerate(levels):
        following = levels[i + 1] if i + 1 < len(levels) else {}
        upper = levels[i + 2] if i + 2 < len(levels) else {}
        members = {m["move_id"]: m["unit_ids"] for m in following.get("movements", [])}
        snapshots = (following.get("next_level_lineage") or {}).get("centers", [])
        proofs = []
        for event in row.get("next_level_center_transitions", []):
            if event["kind"] not in ("expanded_up", "reorganized"):
                continue
            proof = {"event_id": event["event_id"], "center_id": event["center_id"],
                     "status": "unresolved", "level": event["level"],
                     "source_unit_ids": event["unit_ids"], "confirmed_dt": event["confirmed_dt"],
                     "matched_center_id": None, "movement_id": None}
            for center in snapshots:
                ids = center["unit_ids"]
                if center["version"] != 0 or center["level"] != event["level"] or not all(k in members for k in ids):
                    continue
                flattened = [u for k in ids for u in members[k]]
                if flattened != event["unit_ids"] or (center["zd"], center["zg"]) != (event["zd"], event["zg"]):
                    continue
                proof.update(status="center_proven_awaiting_movement", matched_center_id=center["center_id"],
                             formation_unit_ids=ids, confirmed_dt=max(event["confirmed_dt"], center["confirmed_dt"]))
                for movement in upper.get("movements", []):
                    if movement["level"] != event["level"]:
                        continue
                    formations = movement.get("center_formation_unit_ids")
                    if formations and any(formation == ids and tuple(price_range) == (center["zd"], center["zg"])
                                          for formation, price_range in zip(formations, movement["centers"], strict=True)):
                        proof.update(status="closed_with_confirmed_movement", movement_id=movement["move_id"],
                                     confirmed_dt=max(proof["confirmed_dt"], movement["confirmed_dt"]))
                        break
                break
            proofs.append(proof)
        row["upper_center_closures"] = proofs


def point_genealogy(chain):
    """Preserve actual first/second/third point identities and source evidence."""
    if chain is None:
        return None
    nodes, links = [], []
    centers = {}
    for point in chain["first_points"]:
        nodes.append({"id": point["point_id"], "kind": point["kind"], "level": point["level"],
                      "confirmed_dt": point["confirmed_dt"], "price": point["price"],
                      "source_movement_ids": [point["trend_id"], *point["reference_ids"], *point["leave_ids"]],
                      "center_id": point["center"]["center_id"], "scope": "conditional_macd_first_point"})
    known = {n["id"] for n in nodes}
    for context in chain["contexts"]:
        anchor = context["first_point"]["point_id"]
        for field in ("previous_center", "causal_center"):
            center = context[field]
            if center is not None:
                center_id = center["center_id"]
                centers.setdefault(center_id, center)
                links.append({"from": anchor, "to": center_id, "relation": field})
    for key in ("second_points", "third_points"):
        for point in chain[key]:
            context = point["context_id"]
            source = point.get("first_move_id", point.get("leave_move_id"))
            identity = json.dumps([point["kind"], context, source, point["pull_move_id"]], ensure_ascii=False)
            nodes.append({"id": identity, "kind": point["kind"], "level": point["level"],
                          "confirmed_dt": point["confirmed_dt"], "price": point["price"],
                          "source_movement_ids": [source, point["pull_move_id"]], "center_id": point.get("center_id"),
                          "scope": "conditional_on_point_context"})
            if context in known:
                links.append({"from": context, "to": identity, "relation": "confirmed_context"})
            if (center_id := point.get("center_id")) in centers:
                relation = "first_departure_and_retest" if key == "third_points" else "combined_second_third"
                links.append({"from": center_id, "to": identity, "relation": relation})
    return {"nodes": nodes, "links": links, "centers": list(centers.values())}
