class MemoryRepository:
    def __init__(self):
        self.data = {}

    async def get(self, user_id, session_id):
        return self.data.get((user_id, session_id))

    async def save(self, user_id, session):
        self.data[(user_id, session["id"])] = session

    async def create(self, user_id, session):
        key = (user_id, session["id"])
        if key in self.data:
            return False
        self.data[key] = session
        return True

    async def index_report(self, user_id, session):
        self.data.setdefault((user_id, "report-index"), set()).add(session["id"])

    async def list_reports(self, user_id):
        return [self.data[(user_id, session_id)] for session_id in self.data.get((user_id, "report-index"), set())]

    async def get_report_session(self, user_id, session_id):
        session = await self.get(user_id, session_id)
        return session if session and session.get("reports") else None
