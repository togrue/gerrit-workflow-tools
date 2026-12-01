"""What ``src/`` keeps for tests only, for the second vulture pass (``vulture src scripts`` plus this file).

That pass leaves the tests out, so it reports code only tests keep alive. Each name here is
such code on purpose; anything else it reports is dead in the product. Adding a name is a
design decision: say in the commit why the product needs it kept for tests.
"""

from gerrit_workflow_tools.cli.push._reviewer_catalog import ReviewerCatalog
from gerrit_workflow_tools.core.attention._strategy import clear_attention_strategy_cache
from gerrit_workflow_tools.core.gerrit.event_stream import StreamMode
from gerrit_workflow_tools.core.reviewers._strategy import clear_reviewers_strategy_cache
from gerrit_workflow_tools.core.stack.ready_strategy import clear_ready_strategy_cache


_ = (
    # Tests reset a strategy registry's module cache between registries they write.
    clear_attention_strategy_cache,
    clear_ready_strategy_cache,
    clear_reviewers_strategy_cache,
    # Tests wait for the catalog's background worker instead of sleeping.
    ReviewerCatalog.wait_until_idle,
    # ger.eventStream = on: reached by its value, StreamMode("on"), never by name.
    StreamMode.ON,
)
