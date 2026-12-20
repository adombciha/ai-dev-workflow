# auto-improve pipeline

An unattended pipeline that improves the owner's repositories one small pull request at a time, under rules the owner sets.

## Publishing

**Publish**:
Anything that leaves this computer for GitHub: pushing a branch, opening a pull request, posting an issue or a comment.
_Avoid_: post, upload, send

**Public repo**:
A target repository anyone can read; only what is **Published** to it can leak.

**Privacy check**:
The check every **Publish** to a **Public repo** passes first: a local scan for known personal-data patterns, then a second opinion from **Decision**. A failing check keeps the text on this computer.
_Avoid_: privacy gate, privacy scan, filter

**Decision**:
The Gemini model the pipeline asks for small judgements, such as whether text holds personal data or how hard a task is. When it cannot answer, the local scan alone decides and the run records that.
_Avoid_: classifier, judge
