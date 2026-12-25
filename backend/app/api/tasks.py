from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.agent_task import Agent, Task, TaskComment, AgentStatus, TaskStatus
from app.api.schemas import (
    TaskCreate, TaskUpdate, TaskResponse,
    TaskCommentCreate, TaskCommentResponse,
    HeartbeatRequest, HeartbeatResponse,
    AgentResponse,
)

router = APIRouter(prefix="/tasks", tags=["tasks"])


def utcnow():
    return datetime.now(timezone.utc)


@router.get("", response_model=List[TaskResponse])
def list_tasks(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=1000),
    status: Optional[TaskStatus] = None,
    assignee_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    query = db.query(Task)
    if status:
        query = query.filter(Task.status == status)
    if assignee_id:
        query = query.filter(Task.assignee_id == assignee_id)
    return query.offset(skip).limit(limit).all()


@router.get("/{task_id}", response_model=TaskResponse)
def get_task(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(task_in: TaskCreate, db: Session = Depends(get_db)):
    task = Task(**task_in.model_dump())
    db.add(task)
    db.commit()
    db.refresh(task)
    return task


@router.patch("/{task_id}", response_model=TaskResponse)
def update_task(task_id: int, task_in: TaskUpdate, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    update_data = task_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(task, field, value)
    if task.status == TaskStatus.COMPLETED and not task.completed_at:
        task.completed_at = utcnow()
    db.commit()
    db.refresh(task)
    return task


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    db.delete(task)
    db.commit()
    return None


@router.post("/{task_id}/assign/{agent_id}", response_model=TaskResponse)
def assign_task(task_id: int, agent_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    if agent.status != AgentStatus.ACTIVE:
        raise HTTPException(status_code=400, detail="Agent is not active")
    # Budget enforcement: check if agent has enough budget for this task
    if agent.budget_limit > 0 and agent.budget_used + task.budget_limit > agent.budget_limit:
        raise HTTPException(
            status_code=400,
            detail=f"Agent budget exceeded: limit={agent.budget_limit}, used={agent.budget_used}, task requires={task.budget_limit}"
        )
    task.assignee_id = agent_id
    # Governance: if agent has a parent (manager), task goes to in_review for approval
    if agent.parent_id is not None:
        task.status = TaskStatus.IN_REVIEW
    else:
        task.status = TaskStatus.ASSIGNED
    db.commit()
    db.refresh(task)
    return task


@router.post("/{task_id}/approve", response_model=TaskResponse)
def approve_task(task_id: int, db: Session = Depends(get_db)):
    """Allow a parent agent to approve a task in in_review status."""
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.status != TaskStatus.IN_REVIEW:
        raise HTTPException(
            status_code=400,
            detail=f"Task is not in in_review status, current status: {task.status}"
        )
    # Check that the task is assigned to an agent with a parent
    agent = db.query(Agent).filter(Agent.id == task.assignee_id).first()
    if not agent or agent.parent_id is None:
        raise HTTPException(
            status_code=400,
            detail="Only parent agents can approve tasks; this agent has no parent"
        )
    # Approve the task
    task.status = TaskStatus.APPROVED
    if not task.completed_at:
        task.completed_at = utcnow()
    db.commit()
    db.refresh(task)
    return task


@router.post("/{task_id}/reject", response_model=TaskResponse)
def reject_task_endpoint(task_id: int, db: Session = Depends(get_db)):
    """Allow a parent agent to reject a task in in_review status."""
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.status != TaskStatus.IN_REVIEW:
        raise HTTPException(
            status_code=400,
            detail=f"Task is not in in_review status, current status: {task.status}"
        )
    # Check that the task is assigned to an agent with a parent
    agent = db.query(Agent).filter(Agent.id == task.assignee_id).first()
    if not agent or agent.parent_id is None:
        raise HTTPException(
            status_code=400,
            detail="Only parent agents can reject tasks; this agent has no parent"
        )
    # Reject the task - set back to PENDING
    task.status = TaskStatus.PENDING
    task.completed_at = None
    db.commit()
    db.refresh(task)
    return task


def reject_task(task_id: int, db: Session = Depends(get_db)):
    """Allow a parent agent to reject a task in in_review status."""
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.status != TaskStatus.IN_REVIEW:
        raise HTTPException(
            status_code=400,
            detail=f"Task is not in in_review status, current status: {task.status}"
        )
    # Check that the task is assigned to an agent with a parent
    agent = db.query(Agent).filter(Agent.id == task.assignee_id).first()
    if not agent or agent.parent_id is None:
        raise HTTPException(
            status_code=400,
            detail="Only parent agents can reject tasks; this agent has no parent"
        )
    # Reject the task - set back to PENDING
    task.status = TaskStatus.PENDING
    task.completed_at = None
    db.commit()
    db.refresh(task)
    return task


@router.get("/org-chart", response_model=dict)
def get_org_chart(db: Session = Depends(get_db)):
    """Return the hierarchical agent org chart."""
    # Build tree: find all root agents (parent_id is None)
    root_agents = db.query(Agent).filter(Agent.parent_id.is_(None)).all()

    def build_node(agent: Agent) -> dict:
        children = db.query(Agent).filter(Agent.parent_id == agent.id).all()
        return {
            "id": agent.id,
            "name": agent.name,
            "role": agent.role,
            "description": agent.description,
            "status": agent.status,
            "budget_limit": agent.budget_limit,
            "budget_used": agent.budget_used,
            "children": [build_node(child) for child in children],
        }

    return {"root_agents": [build_node(a) for a in root_agents]}

@router.post("/heartbeat", response_model=HeartbeatResponse)
def heartbeat(request: HeartbeatRequest, db: Session = Depends(get_db)):
    agent = db.query(Agent).filter(Agent.id == request.agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    if agent.status != AgentStatus.ACTIVE:
        return HeartbeatResponse(message="agent_not_active")
    task = (
        db.query(Task)
        .filter(Task.assignee_id == agent.id, Task.status == TaskStatus.ASSIGNED)
        .order_by(Task.priority.desc(), Task.created_at)
        .first()
    )
    if not task:
        return HeartbeatResponse(message="no_work")
    # Budget enforcement: check if agent has enough budget for this task
    if agent.budget_limit > 0 and agent.budget_used + task.budget_limit > agent.budget_limit:
        return HeartbeatResponse(message="budget_exceeded")
    task.status = TaskStatus.IN_PROGRESS
    db.commit()
    db.refresh(task)
    return HeartbeatResponse(task=task, message="work_assigned")


@router.post("/{task_id}/comments", response_model=TaskCommentResponse, status_code=status.HTTP_201_CREATED)
def add_comment(task_id: int, comment_in: TaskCommentCreate, agent_id: int = Query(...), db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    agent = db.query(Agent).filter(Agent.id == agent_id).first()
    if not agent:
        raise HTTPException(status_code=404, detail="Agent not found")
    comment = TaskComment(task_id=task_id, agent_id=agent_id, content=comment_in.content)
    db.add(comment)
    db.commit()
    db.refresh(comment)
    return comment


@router.get("/{task_id}/comments", response_model=List[TaskCommentResponse])
def list_comments(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return db.query(TaskComment).filter(TaskComment.task_id == task_id).order_by(TaskComment.created_at).all()
