# Video Summary Redesign 07

## Goal

Turn video summary generation into a note-production pipeline that optimizes for:

- a clear video-level thesis
- 5-8 meaningful chapters
- one explicit theme per chapter
- chapter summaries that read like notes instead of transcript fragments
- 3-5 high-value key points per chapter
- visual evidence chosen after the chapter meaning is known

## New Pipeline

### 1. Evidence Layer

- `video_segments` remain the evidence layer, not the final note layer.
- `segment_frames` remain the visual evidence layer.
- Both are used to support planning and writing, but are no longer rendered as the product itself.

### 2. Planner

The planner reads:

- full transcript excerpt
- segment inventory
- timing and topic hints

It outputs a video-level blueprint:

- `video_thesis`
- `teaching_arc`
- `chapters[]`

Each planned chapter must define:

- `title`
- `theme`
- `role_in_video`
- `why_it_matters`
- `novelty`
- `start_segment_seq_no`
- `end_segment_seq_no`
- `importance_score`
- `should_keep`

This is the step that decides what deserves to become a chapter.

### 3. Writer

The writer receives:

- video thesis
- teaching arc
- one planned chapter
- chapter evidence packet
- transcript excerpt for that chapter

It outputs the reader-facing chapter note:

- `title`
- `theme`
- `role_in_video`
- `why_it_matters`
- `summary`
- `core_takeaway`
- `key_points[]`

`key_points` are structured objects, not string bullets.

### 4. Critic

The critic receives:

- planner chapter
- writer draft
- transcript excerpt

It decides whether:

- the chapter is meaningful
- the title really matches the theme
- summary and takeaway read naturally
- key points are relevant rather than transcript residue

It can either:

- approve
- rewrite
- drop the chapter

### 5. Asset Selection

Visual selection happens after chapter meaning is finalized.

Assets are chosen with:

- chapter bars
- chapter theme
- chapter points
- frame readability / noise scores

Roles:

- `cover_chart`
- `support_chart`
- `whiteboard`

## Data Model Changes

### videos

Added:

- `summary_blueprint_json`

This stores the video-level thesis and teaching arc for UI and debugging.

### video_chapters

Added:

- `theme`
- `role_in_video`
- `why_it_matters`

These fields are now first-class instead of being hidden inside fallback prose.

## UI Direction

The UI should prioritize:

- video thesis above chapter details
- chapter theme in the outline
- role and why-it-matters in the detail view
- visuals as evidence for the chapter, not decoration

## Migration Principle

Do not reuse the old `detail_points` string-template mindset as the primary generation strategy.

Allowed:

- use old heuristics as fallback only

Not allowed:

- generate final chapters by stitching transcript fragments directly into user-visible fields
