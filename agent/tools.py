"""What the agent can do: list tables, price a query, run it. No model or protocol in here.

Every query passes the cost gate. Approval above the limit comes from a callback that the server
wires to a person; nothing the model sends can stand in for it. Every call is logged, which is what
the agent is later measured on (ADR 0005, layer 4).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from cost.estimate import Estimate, NotAllowed, estimate, parse_read_only, table_reads
from cost.gate import Decision, decide, decide_preview
from cost.ledger import month_start
from cost.prices import MB, athena_usd

NAMESPACES = ("athena_marts", "synthetic")  # the agent sees these and nothing else
MAX_ROWS = 100


@dataclass
class Rows:
    columns: list[str]
    rows: list[list]
    scanned_bytes: int
    state: str = "SUCCEEDED"
    error: str = ""


Approver = Callable[[str], bool]


class Toolbox:
    def __init__(
        self,
        catalog,
        run_athena: Callable[[str, str], Rows],
        athena_spent_usd: Callable[[], float],
        log_path: Path,
        namespaces: tuple[str, ...] = NAMESPACES,
    ):
        self.catalog = catalog
        self.run_athena = run_athena  # (sql, default namespace) -> Rows
        self.athena_spent_usd = athena_spent_usd
        self.log_path = Path(log_path)
        self.namespaces = namespaces

    def list_tables(self) -> list[dict]:
        out = []
        for ns in self.namespaces:
            for ident in self.catalog.list_tables(ns):
                table = self.catalog.load_table(ident)
                files = [t.file for t in table.scan().plan_files()]
                out.append(
                    {
                        "table": f"{ns}.{ident[-1]}",
                        "columns": {f.name: str(f.field_type) for f in table.schema().fields},
                        "rows": sum(f.record_count for f in files),
                        "mb": round(sum(f.file_size_in_bytes for f in files) / MB, 1),
                        "partitioned_by": [f.name for f in table.spec().fields],
                        "comment": table.properties.get("comment", ""),
                    }
                )
        return out

    def _estimate(self, sql: str, namespace: str) -> Estimate:
        if namespace not in self.namespaces:
            raise NotAllowed(f"namespace must be one of {', '.join(self.namespaces)}")
        for t in table_reads(parse_read_only(sql)):
            if t.db and t.db.lower() not in self.namespaces:
                raise NotAllowed(f"{t.db} is not open to the agent")
        return estimate(sql, self.catalog, namespace)

    def _decide(self, est: Estimate) -> Decision:
        spent = self.athena_spent_usd() + self._preview_spent_usd()
        if est.preview:
            return decide_preview(est, spent)
        return decide(est, spent, engines=("athena",))  # DuckDB over S3 is not wired yet

    def estimate_query(self, sql: str, namespace: str = "athena_marts") -> dict:
        try:
            est = self._estimate(sql, namespace)
        except NotAllowed as e:
            return {"status": "refused", "reason": str(e)}
        except Exception as e:  # noqa: BLE001 - unknown table or column: run nothing
            return {"status": "error", "reason": f"{type(e).__name__}: {e}"[:300]}
        d = self._decide(est)
        return {"status": "estimated", **self._summary(est, d)}

    def run_query(
        self, sql: str, namespace: str = "athena_marts", approve: Approver | None = None
    ) -> dict:
        checked = self.estimate_query(sql, namespace)
        if checked["status"] != "estimated":
            self._log(sql, checked)
            return checked
        est = self._estimate(sql, namespace)
        d = self._decide(est)
        out = self._summary(est, d)
        if d.action == "refuse":
            out["status"] = "refused"
        elif d.action == "ask_person" and not (
            approve and approve(self.question(sql, d.usd, d.reason))
        ):
            out["status"] = "not_approved"
        else:
            r = self._preview_rows(est) if est.preview else self.run_athena(sql, namespace)
            out["status"] = "ran" if r.state == "SUCCEEDED" else "error"
            out["approved_by_person"] = d.action == "ask_person"
            out["columns"], out["rows"] = r.columns, r.rows[:MAX_ROWS]
            out["rows_cut"] = len(r.rows) > MAX_ROWS
            out["scanned_mb"] = round(r.scanned_bytes / MB, 2)
            if est.preview:
                out["billed_usd"] = d.usd
            else:
                out["billed_usd"] = athena_usd(r.scanned_bytes) if r.state != "FAILED" else 0
            if r.error:
                out["reason"] = r.error
        self._log(sql, {k: v for k, v in out.items() if k != "rows"})
        return out

    def _preview_rows(self, est: Estimate) -> Rows:
        import pyarrow.parquet as pq

        p = est.preview
        io = self.catalog.load_table(p.table).io
        with io.new_input(p.path).open() as f:
            batches = pq.ParquetFile(f).iter_batches(
                batch_size=p.rows, columns=list(dict.fromkeys(c for c, _ in p.columns))
            )
            first = next(batches).to_pylist()
        rows = [[row[c] for c, _ in p.columns] for row in first]
        return Rows([out for _, out in p.columns], rows, p.bytes)

    @staticmethod
    def _summary(est: Estimate, d: Decision) -> dict:
        out = {
            "decision": d.action,
            "engine": d.engine,
            "usd": round(d.usd, 6),
            "reason": d.reason,
            "estimated_mb": round(
                (est.preview.bytes if est.preview else est.scanned_bytes) / MB, 2
            ),
            "tables": [asdict(t) for t in est.tables],
            "notes": est.notes,
        }
        if est.preview:
            out["notes"] = [f"preview: {est.preview.rows} rows read from one file"]
            out.pop("tables")
        return out

    @staticmethod
    def question(sql: str, usd: float, reason: str) -> str:
        return f"Run this query for about USD {usd:.4f}? {reason}.\n\n{sql}"

    def _preview_spent_usd(self) -> float:
        """Athena reports its own spend; previews are downloads, so they are counted here."""
        if not self.log_path.exists():
            return 0.0
        since = month_start().isoformat()
        calls = [json.loads(line) for line in self.log_path.read_text().splitlines()]
        return sum(
            c.get("billed_usd", 0)
            for c in calls
            if c.get("engine") == "preview" and c["at"] >= since
        )

    def _log(self, sql: str, result: dict) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a") as fh:
            entry = {"at": datetime.now(UTC).isoformat(), "sql": sql, **result}
            fh.write(json.dumps(entry, default=str) + "\n")
