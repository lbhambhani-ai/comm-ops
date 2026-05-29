from __future__ import annotations

import json
import os
from typing import Any

import gspread
from google.oauth2.service_account import Credentials

from config import SHEET_ID, SHEET_TABS
from pipeline.models import DuplicateDetectionResult, LegalThreat, RunState

SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


class SheetsWriter:
    def __init__(self, sheet_id: str = SHEET_ID) -> None:
        credentials_json = os.getenv("GOOGLE_SA_JSON")
        if not credentials_json:
            raise RuntimeError("GOOGLE_SA_JSON is required")
        info = json.loads(credentials_json)
        credentials = Credentials.from_service_account_info(info, scopes=SCOPES)
        self.workbook = gspread.authorize(credentials).open_by_key(sheet_id)

    def write_results(
        self,
        duplicate_candidates: list[dict[str, Any]],
        duplicate_results: list[DuplicateDetectionResult],
        legal_threats: list[LegalThreat],
        run: RunState,
    ) -> None:
        self._replace_tab(
            SHEET_TABS["duplicate_conversations"],
            [
                ["User ID", "Name", "Email", "Conversations", "Total Count"],
                *[
                    [
                        item["user_id"],
                        item.get("name"),
                        item.get("email"),
                        json.dumps(item.get("conversations", [])),
                        item.get("total_count", 0),
                    ]
                    for item in duplicate_candidates
                ],
            ],
        )
        merge_rows = [["Primary Conversation", "Duplicate Conversation IDs", "Confidence Score", "Reason", "Auto-Close Decision"]]
        review_rows = [["Primary Conversation", "Duplicate Conversation IDs", "Confidence Score", "Reason"]]
        analysis_rows = [["USER ID", "Analysis Summary", "Duplicate Groups", "Unique Conversations"]]
        for result in duplicate_results:
            analysis_rows.append(
                [
                    result.user_id,
                    result.analysis_summary,
                    json.dumps([group.model_dump() for group in result.duplicate_groups]),
                    json.dumps(result.unique_conversations),
                ]
            )
            for group in result.duplicate_groups:
                decision = "auto-close" if group.confidence >= 0.90 else "review"
                row = [
                    group.primary_conversation_id,
                    json.dumps(group.duplicate_ids),
                    group.confidence,
                    group.reason,
                    decision,
                ]
                merge_rows.append(row)
                if decision == "review":
                    review_rows.append(row[:4])

        self._replace_tab(SHEET_TABS["conversations_to_merge"], merge_rows)
        self._replace_tab(SHEET_TABS["ai_analysis"], analysis_rows)
        self._replace_tab(
            SHEET_TABS["legal_threats"],
            [
                ["Conversation ID", "User ID", "Threat Type", "Severity", "Excerpt", "Confidence", "Detected By"],
                *[
                    [
                        threat.conversation_id,
                        threat.user_id,
                        threat.threat_type,
                        threat.severity,
                        threat.excerpt,
                        threat.confidence,
                        ", ".join(threat.detected_by),
                    ]
                    for threat in legal_threats
                ],
            ],
        )
        self._replace_tab(SHEET_TABS["review_queue"], review_rows)
        self.append_execution_history(run)

    def append_execution_history(self, run: RunState) -> None:
        worksheet = self._worksheet(SHEET_TABS["execution_history"])
        worksheet.append_row(
            [
                run.submitted_at.isoformat(),
                run.run_id,
                run.team_inbox,
                run.status,
                json.dumps(run.counts),
                json.dumps(run.stage_timings),
                run.error or "",
            ]
        )

    def _replace_tab(self, title: str, rows: list[list[Any]]) -> None:
        worksheet = self._worksheet(title)
        worksheet.clear()
        if rows:
            worksheet.update(values=rows, range_name="A1")

    def _worksheet(self, title: str):
        try:
            return self.workbook.worksheet(title)
        except gspread.WorksheetNotFound:
            return self.workbook.add_worksheet(title=title, rows=1000, cols=20)
