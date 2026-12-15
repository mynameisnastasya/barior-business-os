from sqlalchemy import text
from .db import engine, md, evening_drafts

def migrate():
    # Versioned baseline; future migrations must be appended and applied in order.
    with engine.begin() as c:
        if engine.dialect.name=='postgresql':c.execute(text('SELECT pg_advisory_xact_lock(12750261)'))
        c.execute(text('CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)'))
        if c.execute(text('SELECT version FROM schema_migrations WHERE version=1')).first() is None:
            md.create_all(c, tables=[t for t in md.sorted_tables if t.name != 'evening_drafts']);c.execute(text('INSERT INTO schema_migrations (version) VALUES (1)'))
        if c.execute(text('SELECT version FROM schema_migrations WHERE version=2')).first() is None:
            evening_drafts.create(c,checkfirst=True);c.execute(text('INSERT INTO schema_migrations (version) VALUES (2)'))
if __name__=='__main__':migrate()
