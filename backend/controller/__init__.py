"""
Mira Controller Package - Orchestration layer for conversational AI stylist.

Handles:
- Intent classification (understand user requests)
- Workflow execution (call methods layer)
- Response formatting (data → conversation)
- Session state management (remember context)

Usage:
    from controller import MiraController
    
    controller = MiraController(user_id="user-123")
    response = await controller.process_user_request("Create a casual outfit")
    print(response)
"""

from .mira_controller import MiraController
from .session_state import SessionState, ConversationFlow

__all__ = ['MiraController', 'SessionState', 'ConversationFlow']

__version__ = '0.1.0'
