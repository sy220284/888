"""Freeze blinded shape labels, retaining two submissions and adjudication provenance."""
import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re

FIELDS = {
    "chan": "acceptable_chan_movements",
    "elliott": "acceptable_elliott_patterns",
    "gann": "acceptable_gann_trends",
}


def _read(path):
    raw = Path(path).read_bytes()
    return json.loads(raw), sha256(raw).hexdigest()


def _by_id(rows):
    records = {}
    for row in rows:
        key = row["case_id"]
        if not isinstance(key, str) or not key.strip() or key in records:
            raise ValueError("标签案例编号无效或重复")
        records[key] = row
    return records


def _choices(row):
    labels = row.get("labels")
    if (not isinstance(labels, list) or not labels
            or any(not isinstance(label, str) or not label.strip() for label in labels)
            or len(set(labels)) != len(labels)
            or not isinstance(row.get("evidence"), str) or not row["evidence"].strip()):
        raise ValueError("标注需有唯一标签与独立依据")
    return tuple(sorted(labels))


def freeze_labels(pack, pack_sha, first, second, decisions=None):
    if not re.fullmatch("[a-f0-9]{64}", pack["archive_sha256"]) or pack["price_basis"] != "qfq":
        raise ValueError("题包须锁定前复权行情与归档摘要")
    case_rows = _by_id(pack["cases"])
    if not case_rows:
        raise ValueError("标注题包为空")
    submissions = [first, second] if decisions is None else [first, second, decisions]
    reviewers = [submission.get("reviewer") for submission in submissions]
    if (any(not isinstance(name, str) or not name.strip() or name != name.strip() for name in reviewers)
            or len(set(map(str.casefold, reviewers))) != len(reviewers)
            or any(submission.get("pack_sha256") != pack_sha for submission in submissions)):
        raise ValueError("提交人必须不同并使用同一锁定题包")
    a, b = (_by_id(submission["reviews"]) for submission in (first, second))
    if a.keys() != case_rows.keys() or b.keys() != case_rows.keys():
        raise ValueError("两份独立标注必须覆盖同一完整题包")
    arbitration = _by_id(decisions["reviews"]) if decisions else {}
    disputes = {key for key in case_rows if _choices(a[key]) != _choices(b[key])}
    if arbitration.keys() != disputes:
        raise ValueError("分歧案例须由第三人逐项仲裁")
    rows = {}
    for key, case in case_rows.items():
        symbol, period, cutoff, theory = (case[field] for field in ("symbol", "period", "cutoff", "theory"))
        if (not re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", symbol) or period not in ("day", "week", "month")
                or date.fromisoformat(cutoff).isoformat() != cutoff or theory not in FIELDS):
            raise ValueError("案例行情坐标无效")
        row = rows.setdefault((symbol, period, cutoff), {
            "symbol": symbol, "period": period, "cutoff": cutoff, "reviewer": ", ".join(reviewers),
            "evidence": f"locked_pack_sha256:{pack_sha}", "reviewed_cases": {},
        })
        if theory in row["reviewed_cases"]:
            raise ValueError("同一证券周期时点和理论重复登记")
        chosen = arbitration.get(key, a[key])
        row[FIELDS[theory]] = list(_choices(chosen))
        row["reviewed_cases"][theory] = {"case_id": key, "review_1": a[key], "review_2": b[key],
                                        "adjudication": arbitration.get(key)}
    return [rows[key] for key in sorted(rows)]


def check_receipt(labels_path, receipt_path, archive_sha):
    if labels_path is None or receipt_path is None:
        raise ValueError("正式验收须提供双标结果和留痕文件")
    receipt, receipt_sha = _read(receipt_path)
    hashes = receipt.get("source_sha256", {})
    if (receipt.get("schema") != "three-theory-label-freeze-v1"
            or receipt.get("archive_sha256") != archive_sha
            or receipt.get("labels_sha256") != sha256(Path(labels_path).read_bytes()).hexdigest()
            or not {"pack", "review_1", "review_2"} <= hashes.keys()
            or any(not re.fullmatch("[a-f0-9]{64}", h) for h in hashes.values())):
        raise ValueError("双标留痕与本次标签或行情不一致")
    return receipt_sha


def main():
    parser = argparse.ArgumentParser()
    for name in ("pack", "review-1", "review-2", "labels", "receipt"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--adjudication")
    args = parser.parse_args()
    pack, pack_sha = _read(args.pack)
    first, first_sha = _read(args.review_1)
    second, second_sha = _read(args.review_2)
    decisions, decision_sha = _read(args.adjudication) if args.adjudication else (None, None)
    rows = freeze_labels(pack, pack_sha, first, second, decisions)
    data = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows).encode()
    Path(args.labels).write_bytes(data)
    hashes = {"pack": pack_sha, "review_1": first_sha, "review_2": second_sha}
    if decision_sha is not None:
        hashes["adjudication"] = decision_sha
    receipt = {"schema": "three-theory-label-freeze-v1", "archive_sha256": pack["archive_sha256"],
               "source_sha256": hashes, "labels_sha256": sha256(data).hexdigest()}
    Path(args.receipt).write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
