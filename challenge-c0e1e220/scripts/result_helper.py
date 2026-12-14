# -*- coding: utf-8 -*-
"""
result_helper.py — build a result.json skeleton that covers every
output_contract field, then let the agent fill the values.

Usage:
  python3 result_helper.py --contract /app/work/contract_fields.json \
      --out /app/output/result.json [--case-id ID]

contract_fields.json format (written by the agent in S1):
  {"case_id": "...", "fields": ["field1", "field2", ...]}

The skeleton sets every contract field to null and pre-fills case_id,
status="partial", and the honesty/evidence bookkeeping sections. The agent
then edits the skeleton (or regenerates with --fill, see below), so no
contract field can be forgotten.
"""
import argparse
import json
import os


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--contract", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--case-id", default=None)
    args = ap.parse_args()

    with open(args.contract, encoding="utf-8") as f:
        cf = json.load(f)
    case_id = args.case_id or cf.get("case_id", "")
    fields = cf.get("fields", [])
    if not fields:
        fields = ["task_summary", "results", "status", "limitations",
                  "sources", "change_records"]
    skeleton = {"case_id": case_id}
    for fld in fields:
        skeleton[fld] = None
    skeleton.setdefault("status", "partial")
    skeleton.setdefault("sources", [])
    skeleton.setdefault("uncertainty", [])
    skeleton.setdefault("limitations", [])
    skeleton.setdefault("change_records", [])
    skeleton.setdefault("evidence", {})
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(skeleton, f, ensure_ascii=False, indent=1)
    print(json.dumps({"status": "skeleton written", "case_id": case_id,
                      "fields": fields, "out": args.out}, ensure_ascii=False))


if __name__ == "__main__":
    main()
