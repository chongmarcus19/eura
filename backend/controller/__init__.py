"""
Mira Controller Package - Orchestration layer for conversational AI stylist.

Handles:
- Intent classification (understand user requests)
- Workflow execution (call methods layer)
- Response formatting (data → conversation)
- Session state management (remember context)

Usage:
    from controller import EuraController

    controller = EuraController(user_id="user-123")
    response = await controller.process_user_request("Create a casual outfit")
    print(response)
"""

from .fsm_session import EuraState, FSMSession
from .eura_controller import EuraController
from .session_state import ConversationFlow, SessionState

__all__ = ["ConversationFlow", "EuraState", "FSMSession", "EuraController", "SessionState"]

__version__ = "0.1.0"
