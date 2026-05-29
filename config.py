from __future__ import annotations

from dataclasses import dataclass
import os


SHEET_ID = os.getenv("SHEET_ID", "1f5XWorsoAIx8KQbVtxx52-PaRyuXMCBqPDTtw4YXEpU")
SHEET_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/edit?gid=0#gid=0"
SHEET_PREVIEW_URL = f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/preview"
SERVICE_ACCOUNT_EMAIL = "iam-admin-asana@asana-493604.iam.gserviceaccount.com"

DUPLICATE_AUTO_CLOSE_THRESHOLD = float(os.getenv("DUPLICATE_AUTO_CLOSE_THRESHOLD", "0.90"))
DUPLICATE_REVIEW_THRESHOLD = float(os.getenv("DUPLICATE_REVIEW_THRESHOLD", "0.70"))
LEGAL_THREAT_THRESHOLD = float(os.getenv("LEGAL_THREAT_THRESHOLD", "0.75"))
LEGAL_THREAT_BLOCKS_AUTOCLOSE = True
EMBED_DUPLICATE_FAST_PATH = float(os.getenv("EMBED_DUPLICATE_FAST_PATH", "0.90"))
EMBED_LEGAL_CANDIDATE_THRESH = float(os.getenv("EMBED_LEGAL_CANDIDATE_THRESH", "0.78"))

INTERCOM_CONCURRENCY = int(os.getenv("INTERCOM_CONCURRENCY", "50"))
N8N_LLM_WEBHOOK_URL = os.getenv("N8N_LLM_WEBHOOK_URL")
N8N_LLM_WEBHOOK_TOKEN = os.getenv("N8N_LLM_WEBHOOK_TOKEN")

CLOSE_MESSAGE = """Hi,

We noticed that you have contacted Support multiple times regarding your issue. To ensure your concern is handled efficiently and consistently, our team is actively reviewing and working toward a resolution on the oldest open ticket related to this issue.

At this time, no additional action is required from you. We will follow up directly on the original ticket as soon as we have an update or resolution to share. To avoid duplication and potential delays, we will be closing this newer conversation.

Thank you for your patience and understanding while we work to address your request. Please be assured that your inquiry is important to us, and it remains under active review.

Best regards,
Instawork"""


@dataclass(frozen=True)
class TeamInboxOption:
    label: str
    inbox_id: str


TEAM_INBOX_OPTIONS = [
    TeamInboxOption("Pro Payments - 5170811", "5170811"),
    TeamInboxOption("Account Profile - 9950709", "9950709"),
    TeamInboxOption("Pre-booking - 9950715", "9950715"),
    TeamInboxOption("Post-Booking - 9950726", "9950726"),
    TeamInboxOption("Post-Shift - 10070726", "10070726"),
    TeamInboxOption("App Issues - 9950735", "9950735"),
    TeamInboxOption("User Access - 9950727", "9950727"),
    TeamInboxOption("Misc - 9950736", "9950736"),
    TeamInboxOption("All Teams - 0", "0"),
]

TEAM_INBOX_BY_LABEL = {option.label: option for option in TEAM_INBOX_OPTIONS}
TEAM_INBOX_BY_ID = {option.inbox_id: option for option in TEAM_INBOX_OPTIONS}

SHEET_TABS = {
    "duplicate_conversations": "Duplicate Conversations",
    "conversations_to_merge": "Conversations to Merge",
    "ai_analysis": "AI Analysis",
    "legal_threats": "Legal Threats",
    "review_queue": "Review Queue",
    "execution_history": "Execution History",
}
