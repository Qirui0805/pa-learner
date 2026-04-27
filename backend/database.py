import aiosqlite
from pathlib import Path

DATA_DIR = Path(__file__).parent.parent / "data"
DB_PATH = DATA_DIR / "bar_plot.db"
VIDEO_DIR = DATA_DIR / "videos"
FRAME_DIR = DATA_DIR / "frames"
TRANSCRIPT_DIR = DATA_DIR / "transcripts"
EXPORT_DIR = DATA_DIR / "exports"


def _notebook_highlights_schema_sql() -> str:
    return """
        CREATE TABLE IF NOT EXISTS notebook_highlights (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            video_id            INTEGER NOT NULL,
            chapter_id          INTEGER NOT NULL,
            claim_id            INTEGER,
            anchor_id           TEXT NOT NULL UNIQUE,
            block_key           TEXT NOT NULL,
            block_title         TEXT NOT NULL,
            anchor_text         TEXT NOT NULL,
            video_title         TEXT NOT NULL,
            chapter_seq_no      INTEGER,
            chapter_title       TEXT NOT NULL,
            chapter_theme       TEXT,
            claim_seq_no        INTEGER,
            save_source         TEXT NOT NULL DEFAULT 'manual',
            has_comment_thread  INTEGER NOT NULL DEFAULT 0,
            last_comment_thread_id INTEGER,
            created_at          TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
            FOREIGN KEY(chapter_id) REFERENCES note_chapters(id) ON DELETE CASCADE,
            FOREIGN KEY(claim_id) REFERENCES chapter_claims(id) ON DELETE CASCADE,
            FOREIGN KEY(last_comment_thread_id) REFERENCES notebook_comment_threads(id) ON DELETE SET NULL
        );
    """


def _notebook_highlights_indexes_sql() -> str:
    return """
        CREATE INDEX IF NOT EXISTS idx_notebook_highlights_updated
            ON notebook_highlights(updated_at DESC, id DESC);

        CREATE INDEX IF NOT EXISTS idx_notebook_highlights_video
            ON notebook_highlights(video_id, chapter_id, anchor_id);
    """


async def _migrate_notebook_highlights_if_needed(db: aiosqlite.Connection):
    async with db.execute("PRAGMA table_info(notebook_highlights)") as cur:
        columns = await cur.fetchall()

    if not columns:
        await db.executescript(_notebook_highlights_schema_sql())
        await db.executescript(_notebook_highlights_indexes_sql())
        return

    column_names = {row[1] for row in columns}
    required_columns = {"anchor_id", "block_key", "block_title", "anchor_text"}
    if required_columns.issubset(column_names):
        await db.executescript(_notebook_highlights_indexes_sql())
        return

    legacy_table_name = "notebook_highlights__legacy"
    await db.execute(f"DROP TABLE IF EXISTS {legacy_table_name}")
    await db.execute(f"ALTER TABLE notebook_highlights RENAME TO {legacy_table_name}")
    await db.executescript(_notebook_highlights_schema_sql())

    def legacy_column(name: str) -> str:
        return name if name in column_names else "NULL"

    block_key_expr = legacy_column("block_key")
    if block_key_expr == "NULL":
        block_key_expr = "CASE WHEN claim_id IS NULL THEN 'chapter_summary' ELSE 'claim' END"

    block_title_expr = "COALESCE("
    if "block_title" in column_names:
        block_title_expr += "block_title, "
    if "claim_title" in column_names:
        block_title_expr += "claim_title, "
    block_title_expr += "chapter_title, 'Selected block')"

    anchor_text_expr = "COALESCE("
    if "anchor_text" in column_names:
        anchor_text_expr += "anchor_text, "
    if "claim_body" in column_names:
        anchor_text_expr += "claim_body, "
    anchor_text_expr += "'')"

    await db.execute(
        f"""
        INSERT OR REPLACE INTO notebook_highlights (
            id,
            video_id,
            chapter_id,
            claim_id,
            anchor_id,
            block_key,
            block_title,
            anchor_text,
            video_title,
            chapter_seq_no,
            chapter_title,
            chapter_theme,
            claim_seq_no,
            save_source,
            has_comment_thread,
            last_comment_thread_id,
            created_at,
            updated_at
        )
        SELECT
            id,
            video_id,
            chapter_id,
            claim_id,
            CAST(chapter_id AS TEXT) || ':' ||
                COALESCE(CAST(claim_id AS TEXT), 'chapter') || ':' ||
                COALESCE({block_key_expr}, 'claim'),
            COALESCE({block_key_expr}, 'claim'),
            {block_title_expr},
            {anchor_text_expr},
            COALESCE(video_title, 'Video ' || CAST(video_id AS TEXT)),
            chapter_seq_no,
            COALESCE(chapter_title, 'Selected chapter'),
            chapter_theme,
            claim_seq_no,
            COALESCE(save_source, 'manual'),
            COALESCE(has_comment_thread, 0),
            last_comment_thread_id,
            COALESCE(created_at, datetime('now')),
            COALESCE(updated_at, created_at, datetime('now'))
        FROM {legacy_table_name}
        """
    )
    await db.execute(f"DROP TABLE {legacy_table_name}")
    await db.executescript(_notebook_highlights_indexes_sql())


async def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    FRAME_DIR.mkdir(parents=True, exist_ok=True)
    TRANSCRIPT_DIR.mkdir(parents=True, exist_ok=True)
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("PRAGMA foreign_keys = ON")
        await db.executescript(f"""
            CREATE TABLE IF NOT EXISTS symbols (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol      TEXT NOT NULL,
                name        TEXT,
                exchange    TEXT NOT NULL,
                asset_type  TEXT NOT NULL,
                interval    TEXT NOT NULL,
                row_count   INTEGER NOT NULL DEFAULT 0,
                start_date  TEXT,
                end_date    TEXT,
                file_path   TEXT NOT NULL,
                created_at  TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(symbol, exchange, interval)
            );

            CREATE TABLE IF NOT EXISTS annotations (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol      TEXT NOT NULL,
                exchange    TEXT NOT NULL,
                type        TEXT NOT NULL,
                payload     TEXT NOT NULL,
                created_at  TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE INDEX IF NOT EXISTS idx_annotations_symbol
                ON annotations(symbol, exchange);

            CREATE TABLE IF NOT EXISTS videos (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                title               TEXT NOT NULL,
                instructor          TEXT,
                course_name         TEXT,
                source_type         TEXT NOT NULL DEFAULT 'upload',
                source_path         TEXT NOT NULL,
                duration_seconds    REAL,
                language            TEXT DEFAULT 'zh',
                market              TEXT,
                symbol_name         TEXT,
                timeframe           TEXT,
                symbol_id           INTEGER,
                summary_blueprint_json TEXT,
                transcript_status   TEXT NOT NULL DEFAULT 'pending',
                segment_status      TEXT NOT NULL DEFAULT 'pending',
                summary_status      TEXT NOT NULL DEFAULT 'pending',
                align_status        TEXT NOT NULL DEFAULT 'pending',
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(symbol_id) REFERENCES symbols(id)
            );

            CREATE TABLE IF NOT EXISTS video_segments (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id            INTEGER NOT NULL,
                seq_no              INTEGER NOT NULL,
                start_seconds       REAL NOT NULL,
                end_seconds         REAL NOT NULL,
                segment_type        TEXT NOT NULL DEFAULT 'lecture',
                title               TEXT,
                transcript_text     TEXT,
                transcript_json     TEXT,
                speaker_notes       TEXT,
                key_topic           TEXT,
                importance_score    REAL DEFAULT 0,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
                UNIQUE(video_id, seq_no)
            );

            CREATE TABLE IF NOT EXISTS segment_frames (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                segment_id          INTEGER NOT NULL,
                seq_no              INTEGER NOT NULL,
                frame_time_seconds  REAL NOT NULL,
                image_path          TEXT NOT NULL,
                chart_crop_path     TEXT,
                width               INTEGER,
                height              INTEGER,
                ocr_text            TEXT,
                ocr_json            TEXT,
                vision_json         TEXT,
                is_primary          INTEGER NOT NULL DEFAULT 0,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(segment_id) REFERENCES video_segments(id) ON DELETE CASCADE,
                UNIQUE(segment_id, seq_no)
            );

            CREATE TABLE IF NOT EXISTS notes (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id            INTEGER NOT NULL,
                segment_id          INTEGER NOT NULL,
                note_type           TEXT NOT NULL DEFAULT 'lesson_note',
                title               TEXT NOT NULL,
                summary             TEXT NOT NULL,
                detail_markdown     TEXT,
                trading_rule        TEXT,
                risk_warning        TEXT,
                teacher_intent      TEXT,
                review_status       TEXT NOT NULL DEFAULT 'draft',
                primary_frame_id    INTEGER,
                created_by          TEXT NOT NULL DEFAULT 'ai',
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
                FOREIGN KEY(segment_id) REFERENCES video_segments(id) ON DELETE CASCADE,
                FOREIGN KEY(primary_frame_id) REFERENCES segment_frames(id)
            );

            CREATE TABLE IF NOT EXISTS note_chart_links (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                note_id             INTEGER NOT NULL,
                frame_id            INTEGER,
                link_mode           TEXT NOT NULL,
                symbol_id           INTEGER,
                timeframe           TEXT,
                bar_start_time      INTEGER,
                bar_end_time        INTEGER,
                price_low           REAL,
                price_high          REAL,
                image_x             REAL,
                image_y             REAL,
                image_w             REAL,
                image_h             REAL,
                payload_json        TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(note_id) REFERENCES notes(id) ON DELETE CASCADE,
                FOREIGN KEY(frame_id) REFERENCES segment_frames(id),
                FOREIGN KEY(symbol_id) REFERENCES symbols(id)
            );

            CREATE TABLE IF NOT EXISTS video_chapters (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id            INTEGER NOT NULL,
                seq_no              INTEGER NOT NULL,
                title               TEXT NOT NULL,
                theme               TEXT,
                role_in_video       TEXT,
                why_it_matters      TEXT,
                teaching_goal       TEXT,
                summary             TEXT NOT NULL,
                core_takeaway       TEXT,
                start_seconds       REAL NOT NULL,
                end_seconds         REAL NOT NULL,
                chapter_type        TEXT NOT NULL DEFAULT 'lesson',
                confidence          REAL NOT NULL DEFAULT 0,
                outline_json        TEXT,
                review_status       TEXT NOT NULL DEFAULT 'draft',
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
                UNIQUE(video_id, seq_no)
            );

            CREATE TABLE IF NOT EXISTS video_chapter_segments (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                chapter_id          INTEGER NOT NULL,
                segment_id          INTEGER NOT NULL,
                seq_no              INTEGER NOT NULL,
                role                TEXT NOT NULL DEFAULT 'body',
                score               REAL NOT NULL DEFAULT 0,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(chapter_id) REFERENCES video_chapters(id) ON DELETE CASCADE,
                FOREIGN KEY(segment_id) REFERENCES video_segments(id) ON DELETE CASCADE,
                UNIQUE(chapter_id, segment_id)
            );

            CREATE TABLE IF NOT EXISTS video_chapter_points (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                chapter_id          INTEGER NOT NULL,
                seq_no              INTEGER NOT NULL,
                point_title         TEXT NOT NULL,
                point_body          TEXT NOT NULL,
                point_type          TEXT NOT NULL DEFAULT 'insight',
                evidence_json       TEXT,
                bar_numbers_json    TEXT,
                importance_score    REAL NOT NULL DEFAULT 0,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(chapter_id) REFERENCES video_chapters(id) ON DELETE CASCADE,
                UNIQUE(chapter_id, seq_no)
            );

            CREATE TABLE IF NOT EXISTS video_chapter_assets (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                chapter_id          INTEGER NOT NULL,
                point_id            INTEGER,
                frame_id            INTEGER,
                asset_role          TEXT NOT NULL DEFAULT 'cover_chart',
                caption             TEXT,
                image_x             REAL,
                image_y             REAL,
                image_w             REAL,
                image_h             REAL,
                score               REAL NOT NULL DEFAULT 0,
                payload_json        TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(chapter_id) REFERENCES video_chapters(id) ON DELETE CASCADE,
                FOREIGN KEY(point_id) REFERENCES video_chapter_points(id) ON DELETE SET NULL,
                FOREIGN KEY(frame_id) REFERENCES segment_frames(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS video_sentences (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id            INTEGER NOT NULL,
                seq_no              INTEGER NOT NULL,
                start_seconds       REAL NOT NULL,
                end_seconds         REAL NOT NULL,
                text                TEXT NOT NULL,
                speaker             TEXT,
                language            TEXT,
                tokens_json         TEXT,
                semantic_tags_json  TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
                UNIQUE(video_id, seq_no)
            );

            CREATE TABLE IF NOT EXISTS video_visual_spans (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id            INTEGER NOT NULL,
                seq_no              INTEGER NOT NULL,
                start_seconds       REAL NOT NULL,
                end_seconds         REAL NOT NULL,
                frame_time_seconds  REAL NOT NULL,
                image_path          TEXT,
                width               INTEGER,
                height              INTEGER,
                ocr_text            TEXT,
                ocr_json            TEXT,
                vision_json         TEXT,
                content_type        TEXT,
                chart_score         REAL NOT NULL DEFAULT 0,
                whiteboard_score    REAL NOT NULL DEFAULT 0,
                noise_score         REAL NOT NULL DEFAULT 0,
                readability_score   REAL NOT NULL DEFAULT 0,
                bar_refs_json       TEXT,
                payload_json        TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
                UNIQUE(video_id, seq_no)
            );

            CREATE TABLE IF NOT EXISTS video_story_maps (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id            INTEGER NOT NULL,
                video_thesis        TEXT,
                teaching_arc_json   TEXT,
                planner_payload_json TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
                UNIQUE(video_id)
            );

            CREATE TABLE IF NOT EXISTS note_chapters (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id            INTEGER NOT NULL,
                seq_no              INTEGER NOT NULL,
                title               TEXT NOT NULL,
                theme               TEXT,
                role_in_video       TEXT,
                why_it_matters      TEXT,
                summary             TEXT NOT NULL,
                core_takeaway       TEXT,
                start_seconds       REAL NOT NULL,
                end_seconds         REAL NOT NULL,
                chapter_type        TEXT NOT NULL DEFAULT 'lesson',
                confidence          REAL NOT NULL DEFAULT 0,
                critic_status       TEXT NOT NULL DEFAULT 'draft',
                evidence_summary    TEXT,
                payload_json        TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
                UNIQUE(video_id, seq_no)
            );

            CREATE TABLE IF NOT EXISTS chapter_claims (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                chapter_id          INTEGER NOT NULL,
                seq_no              INTEGER NOT NULL,
                title               TEXT NOT NULL,
                body                TEXT NOT NULL,
                point_kind          TEXT NOT NULL DEFAULT 'insight',
                importance_score    REAL NOT NULL DEFAULT 0,
                payload_json        TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(chapter_id) REFERENCES note_chapters(id) ON DELETE CASCADE,
                UNIQUE(chapter_id, seq_no)
            );

            CREATE TABLE IF NOT EXISTS chapter_evidence_links (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                chapter_id          INTEGER NOT NULL,
                claim_id            INTEGER,
                sentence_id         INTEGER,
                visual_span_id      INTEGER,
                evidence_role       TEXT NOT NULL DEFAULT 'support',
                quote_text          TEXT,
                score               REAL NOT NULL DEFAULT 0,
                payload_json        TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(chapter_id) REFERENCES note_chapters(id) ON DELETE CASCADE,
                FOREIGN KEY(claim_id) REFERENCES chapter_claims(id) ON DELETE CASCADE,
                FOREIGN KEY(sentence_id) REFERENCES video_sentences(id) ON DELETE CASCADE,
                FOREIGN KEY(visual_span_id) REFERENCES video_visual_spans(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS chapter_visuals (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                chapter_id          INTEGER NOT NULL,
                claim_id            INTEGER,
                visual_span_id      INTEGER,
                asset_role          TEXT NOT NULL DEFAULT 'hero_chart',
                caption             TEXT,
                image_path          TEXT,
                image_x             REAL,
                image_y             REAL,
                image_w             REAL,
                image_h             REAL,
                score               REAL NOT NULL DEFAULT 0,
                payload_json        TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(chapter_id) REFERENCES note_chapters(id) ON DELETE CASCADE,
                FOREIGN KEY(claim_id) REFERENCES chapter_claims(id) ON DELETE SET NULL,
                FOREIGN KEY(visual_span_id) REFERENCES video_visual_spans(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS notebook_comment_threads (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id            INTEGER NOT NULL,
                chapter_id          INTEGER NOT NULL,
                claim_id            INTEGER,
                block_key           TEXT NOT NULL,
                block_title         TEXT,
                anchor_text         TEXT NOT NULL,
                status              TEXT NOT NULL DEFAULT 'open',
                payload_json        TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE,
                FOREIGN KEY(chapter_id) REFERENCES note_chapters(id) ON DELETE CASCADE,
                FOREIGN KEY(claim_id) REFERENCES chapter_claims(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS notebook_comment_messages (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                thread_id           INTEGER NOT NULL,
                role                TEXT NOT NULL,
                body                TEXT NOT NULL,
                provider            TEXT,
                model               TEXT,
                payload_json        TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(thread_id) REFERENCES notebook_comment_threads(id) ON DELETE CASCADE
            );

            {_notebook_highlights_schema_sql()}

            CREATE TABLE IF NOT EXISTS processing_jobs (
                id                  INTEGER PRIMARY KEY AUTOINCREMENT,
                video_id            INTEGER NOT NULL,
                job_type            TEXT NOT NULL,
                status              TEXT NOT NULL DEFAULT 'queued',
                progress            REAL NOT NULL DEFAULT 0,
                status_message      TEXT,
                input_json          TEXT,
                output_json         TEXT,
                error_message       TEXT,
                cancel_requested_at TEXT,
                started_at          TEXT,
                finished_at         TEXT,
                created_at          TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at          TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY(video_id) REFERENCES videos(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_videos_symbol_id
                ON videos(symbol_id);

            CREATE INDEX IF NOT EXISTS idx_segments_video_seq
                ON video_segments(video_id, seq_no);

            CREATE INDEX IF NOT EXISTS idx_frames_segment_seq
                ON segment_frames(segment_id, seq_no);

            CREATE INDEX IF NOT EXISTS idx_notes_segment
                ON notes(segment_id);

            CREATE INDEX IF NOT EXISTS idx_note_chart_links_note
                ON note_chart_links(note_id);

            CREATE INDEX IF NOT EXISTS idx_video_chapters_video_seq
                ON video_chapters(video_id, seq_no);

            CREATE INDEX IF NOT EXISTS idx_video_chapter_segments_chapter
                ON video_chapter_segments(chapter_id, seq_no);

            CREATE INDEX IF NOT EXISTS idx_video_chapter_segments_segment
                ON video_chapter_segments(segment_id);

            CREATE INDEX IF NOT EXISTS idx_video_chapter_points_chapter
                ON video_chapter_points(chapter_id, seq_no);

            CREATE INDEX IF NOT EXISTS idx_video_chapter_assets_chapter
                ON video_chapter_assets(chapter_id, asset_role, id);

            CREATE INDEX IF NOT EXISTS idx_video_sentences_video_seq
                ON video_sentences(video_id, seq_no);

            CREATE INDEX IF NOT EXISTS idx_video_visual_spans_video_seq
                ON video_visual_spans(video_id, seq_no);

            CREATE INDEX IF NOT EXISTS idx_video_story_maps_video
                ON video_story_maps(video_id);

            CREATE INDEX IF NOT EXISTS idx_note_chapters_video_seq
                ON note_chapters(video_id, seq_no);

            CREATE INDEX IF NOT EXISTS idx_chapter_claims_chapter
                ON chapter_claims(chapter_id, seq_no);

            CREATE INDEX IF NOT EXISTS idx_chapter_evidence_links_chapter
                ON chapter_evidence_links(chapter_id, claim_id, id);

            CREATE INDEX IF NOT EXISTS idx_chapter_visuals_chapter
                ON chapter_visuals(chapter_id, asset_role, id);

            CREATE INDEX IF NOT EXISTS idx_notebook_comment_threads_chapter
                ON notebook_comment_threads(chapter_id, claim_id, block_key, id);

            CREATE INDEX IF NOT EXISTS idx_notebook_comment_messages_thread
                ON notebook_comment_messages(thread_id, id);

            {_notebook_highlights_indexes_sql()}

            CREATE INDEX IF NOT EXISTS idx_jobs_video_type
                ON processing_jobs(video_id, job_type);
        """)
        async with db.execute("PRAGMA table_info(processing_jobs)") as cur:
            processing_job_columns = {row[1] for row in await cur.fetchall()}
        async with db.execute("PRAGMA table_info(videos)") as cur:
            video_columns = {row[1] for row in await cur.fetchall()}
        async with db.execute("PRAGMA table_info(video_chapters)") as cur:
            chapter_columns = {row[1] for row in await cur.fetchall()}
        if "summary_blueprint_json" not in video_columns:
            await db.execute("ALTER TABLE videos ADD COLUMN summary_blueprint_json TEXT")
        if "theme" not in chapter_columns:
            await db.execute("ALTER TABLE video_chapters ADD COLUMN theme TEXT")
        if "role_in_video" not in chapter_columns:
            await db.execute("ALTER TABLE video_chapters ADD COLUMN role_in_video TEXT")
        if "why_it_matters" not in chapter_columns:
            await db.execute("ALTER TABLE video_chapters ADD COLUMN why_it_matters TEXT")
        if "status_message" not in processing_job_columns:
            await db.execute("ALTER TABLE processing_jobs ADD COLUMN status_message TEXT")
        if "cancel_requested_at" not in processing_job_columns:
            await db.execute("ALTER TABLE processing_jobs ADD COLUMN cancel_requested_at TEXT")
        await _migrate_notebook_highlights_if_needed(db)
        await db.commit()


class DBConnection:
    def __init__(self):
        self._db = None

    async def __aenter__(self):
        self._db = await aiosqlite.connect(DB_PATH)
        self._db.row_factory = aiosqlite.Row
        await self._db.execute("PRAGMA foreign_keys = ON")
        return self._db

    async def __aexit__(self, *args):
        await self._db.close()


async def get_db():
    async with DBConnection() as db:
        yield db
