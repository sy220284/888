"""Atomically install a current, merged daily truth report into a local data store."""
import argparse
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.theory_truth_report import current_report

NAME = "theory-truth-report.json"


def publish(source: Path, data_dir: Path) -> dict:
    data_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".truth-report-", dir=data_dir) as stage:
        staged = Path(stage) / NAME
        shutil.copyfile(source, staged)
        summary = current_report(SimpleNamespace(store=SimpleNamespace(data_dir=stage)))
        if summary["status"] != "verified":
            raise ValueError("仅可发布当前算法、前复权日线81笔、完整逐日网格的合并报告")
        with staged.open("rb") as stream:
            os.fsync(stream.fileno())
        os.replace(staged, data_dir / NAME)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    args = parser.parse_args()
    import json
    print(json.dumps(publish(args.report, args.data_dir), ensure_ascii=False))


if __name__ == "__main__":
    main()
