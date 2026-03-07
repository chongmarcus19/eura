"""
User memory routes for Eura.
Persistent cross-session memory: preferences, events, feedback, facts.
"""

from fastapi import APIRouter, HTTPException, status, Depends, Query
from typing import Dict, Any, Optional
import logging

from api.schemas import ApiResponse, AddMemoryRequest, UpdateMemoryRequest
from api.auth import get_current_user
from api.models import UserMemoryModel

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/memories", tags=["User Memory"])

memory_model = UserMemoryModel()


@router.get("", response_model=ApiResponse)
async def get_memories(
    memory_type: Optional[str] = Query(None, description="Filter by type: preference, event, feedback, fact"),
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Get user's stored memories."""
    if memory_type and memory_type not in UserMemoryModel.VALID_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid memory_type. Must be one of: {UserMemoryModel.VALID_TYPES}",
        )

    memories = memory_model.get_memories(
        user_id=current_user["user_id"],
        memory_type=memory_type,
        limit=limit,
    )

    return {"success": True, "data": {"memories": memories, "count": len(memories)}, "error": None}


@router.post("", response_model=ApiResponse, status_code=status.HTTP_201_CREATED)
async def add_memory(
    request: AddMemoryRequest,
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Add a memory (explicit user action or system extraction)."""
    try:
        memory = memory_model.add_memory(
            user_id=current_user["user_id"],
            memory_type=request.memory_type,
            content=request.content,
            source=request.source,
            confidence=request.confidence,
            metadata=request.metadata,
        )
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    if not memory:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to save memory",
        )

    return {"success": True, "data": memory, "error": None}


@router.put("/{memory_id}", response_model=ApiResponse)
async def update_memory(
    memory_id: str,
    request: UpdateMemoryRequest,
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Update an existing memory's content, confidence, or metadata."""
    if request.content is None and request.confidence is None and request.metadata is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="At least one of content, confidence, or metadata must be provided",
        )

    updated = memory_model.update_memory(
        memory_id=memory_id,
        user_id=current_user["user_id"],
        content=request.content,
        confidence=request.confidence,
        metadata=request.metadata,
    )

    if not updated:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Memory not found or nothing to update",
        )

    return {"success": True, "data": updated, "error": None}


@router.delete("/{memory_id}", response_model=ApiResponse)
async def delete_memory(
    memory_id: str,
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Delete a specific memory."""
    deleted = memory_model.delete_memory(memory_id, current_user["user_id"])

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Memory not found",
        )

    return {"success": True, "data": {"message": "Memory deleted"}, "error": None}


@router.delete("", response_model=ApiResponse)
async def delete_memories_by_type(
    memory_type: str = Query(..., description="Delete all memories of this type"),
    current_user: dict = Depends(get_current_user),
) -> Dict[str, Any]:
    """Delete all memories of a given type."""
    if memory_type not in UserMemoryModel.VALID_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid memory_type. Must be one of: {UserMemoryModel.VALID_TYPES}",
        )

    count = memory_model.delete_memories_by_type(current_user["user_id"], memory_type)

    return {"success": True, "data": {"deleted_count": count}, "error": None}
