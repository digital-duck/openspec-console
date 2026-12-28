"""a session per coding agent in a conversation, and which agent, provider and model ran each turn

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa


revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

_TURN_COLUMNS = ('agent', 'agent_version', 'provider', 'model')


def upgrade() -> None:
    op.add_column('chat_session', sa.Column('agent_sessions', sa.JSON(), nullable=True))
    for name in _TURN_COLUMNS:
        op.add_column('chat_turn', sa.Column(name, sa.String(), nullable=True))

    # until now every agent was Claude Code
    chats = sa.table('chat_session', sa.column('id', sa.Uuid()), sa.column('agent_session_id', sa.String()),
                     sa.column('agent_sessions', sa.JSON()))
    events = sa.table('chat_event', sa.column('session_id', sa.Uuid()), sa.column('seq', sa.Integer()))
    turns = sa.table('chat_turn', sa.column('runner', sa.String()), sa.column('agent', sa.String()), sa.column('provider', sa.String()))
    bind = op.get_bind()
    last = dict(bind.execute(sa.select(events.c.session_id, sa.func.max(events.c.seq)).group_by(events.c.session_id)).all())
    for row in bind.execute(sa.select(chats.c.id, chats.c.agent_session_id).where(chats.c.agent_session_id.is_not(None))).all():
        bind.execute(chats.update().where(chats.c.id == row.id)
                     .values(agent_sessions={'claude': {'id': row.agent_session_id, 'seq': last.get(row.id, -1)}}))
    bind.execute(turns.update().where(turns.c.runner.in_(['cli', 'sdk'])).values(agent='claude', provider='anthropic'))


def downgrade() -> None:
    with op.batch_alter_table('chat_turn') as table:
        for name in _TURN_COLUMNS:
            table.drop_column(name)
    with op.batch_alter_table('chat_session') as table:
        table.drop_column('agent_sessions')
