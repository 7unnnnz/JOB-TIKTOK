import time
from datetime import datetime
from typing import Dict, Any, Optional
from app.core.logging import logger

LIVE_ACCOUNT_STATUSES: Dict[int, Dict[str, Any]] = {}

class AccountStatusManager:
    """
    In-memory registry for real-time account automation activity tracking.
    Enables frontend UI to display live status, progress bar, and current action for each account.
    """

    @classmethod
    def set_status(
        cls,
        account_id: int,
        state: str,
        message: str,
        progress: int = 0,
        extra: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Updates the operational status of an account.
        States: 'IDLE' | 'RUNNING_FYP' | 'RUNNING_SETUP' | 'RUNNING_WARMUP' | 'MANUAL_TAKEOVER' | 'ERROR'
        """
        now = datetime.now()
        time_str = now.strftime("%H:%M:%S")

        current = LIVE_ACCOUNT_STATUSES.get(account_id, {})
        entry = {
            "account_id": account_id,
            "state": state,
            "message": message,
            "progress": progress,
            "updated_at": time_str,
            "timestamp": time.time(),
            "last_action": message if state != "IDLE" else current.get("last_action", message),
            "last_completed_at": time_str if state == "IDLE" and progress == 100 else current.get("last_completed_at"),
            "extra": extra or {}
        }
        LIVE_ACCOUNT_STATUSES[account_id] = entry
        return entry

    @classmethod
    def get_status(cls, account_id: int) -> Dict[str, Any]:
        """Gets live status for a specific account."""
        if account_id in LIVE_ACCOUNT_STATUSES:
            return LIVE_ACCOUNT_STATUSES[account_id]
        return {
            "account_id": account_id,
            "state": "IDLE",
            "message": "Sẵn sàng (Rảnh rỗi)",
            "progress": 0,
            "updated_at": None,
            "timestamp": time.time(),
            "last_action": None,
            "last_completed_at": None,
            "extra": {}
        }

    @classmethod
    def get_all_statuses(cls) -> Dict[str, Any]:
        """Returns map of account_id -> status object."""
        return {str(k): v for k, v in LIVE_ACCOUNT_STATUSES.items()}

    @classmethod
    def reset_status(cls, account_id: int):
        """Resets status to IDLE."""
        cls.set_status(account_id, "IDLE", "Sẵn sàng (Rảnh rỗi)", 0)

    @classmethod
    def reset_all(cls):
        """Resets all live statuses."""
        LIVE_ACCOUNT_STATUSES.clear()
