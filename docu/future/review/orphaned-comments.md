# Orphaned local comments

| | |
|--|--|
| **Status** | Not started |
| **Today** | [spec/commands/comment.md § The local comment store](../../spec/commands/comment.md#the-local-comment-store) |

A triplet in `refs/ger/comments` that is neither in the local stack nor on Gerrit is
**orphaned**, usually after a squash (a reorder keeps the Change-Id and so the triplet).

- `ger log` counts orphans.
- ger offers to move them to the stack commit whose files contain the anchored text.
- `ger fix`, and squashes made by `ger rebase`, move them directly.
- Only `ger comment --gc` deletes, and it prints what it removes.
