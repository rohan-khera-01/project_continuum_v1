import pytest
import uuid
from sqlalchemy import select
from app.models.snapshot import ProjectSnapshot
from app.models.agent_flow_log import AgentFlowLog
from app.services.persistence import PersistenceService

@pytest.mark.asyncio
async def test_snapshot_status_initialization(db_session):
    """Verify that a new snapshot starts as 'pending'."""
    persistence = PersistenceService(db_session)
    project_id = uuid.uuid4()
    
    snapshot = await persistence.create_empty_snapshot(project_id)
    assert snapshot.status == "pending"
    assert snapshot.architecture_summary == "Generation in progress..."

@pytest.mark.asyncio
async def test_agent_flow_logging(db_session):
    """Verify that agent interactions are correctly logged."""
    persistence = PersistenceService(db_session)
    project_id = uuid.uuid4()
    snapshot_id = uuid.uuid4()
    
    log = await persistence.save_agent_flow_log(
        project_id=project_id,
        snapshot_id=snapshot_id,
        agent_name="TestAgent",
        prompt_content="Hello LLM",
        response_content="Hello Human",
        processing_time_ms=150.5,
        tokens_prompt=10,
        tokens_completion=5
    )
    
    assert log.agent_name == "TestAgent"
    assert log.processing_time_ms == 150.5
    assert log.tokens_prompt == 10
    
    # Verify retrieval
    stmt = select(AgentFlowLog).where(AgentFlowLog.id == log.id)
    result = await db_session.execute(stmt)
    retrieved = result.scalar_one()
    assert retrieved.prompt_content == "Hello LLM"

@pytest.mark.asyncio
async def test_snapshot_failure_tracking(db_session):
    """Verify that failed snapshots record the error message."""
    persistence = PersistenceService(db_session)
    project_id = uuid.uuid4()
    snapshot = await persistence.create_empty_snapshot(project_id)
    
    await persistence.fail_snapshot(snapshot.id, "LLM Timeout")
    
    # Re-fetch
    stmt = select(ProjectSnapshot).where(ProjectSnapshot.id == snapshot.id)
    result = await db_session.execute(stmt)
    updated = result.scalar_one()
    
    assert updated.status == "failed"
    assert updated.error_message == "LLM Timeout"
