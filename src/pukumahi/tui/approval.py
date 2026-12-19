"""An Approval inline in a Thread: its text and the keys that answer it."""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from textual.binding import Binding, BindingType
from textual.widgets import Static

from pukumahi.cli import answer_keys, describe_approval
from pukumahi.data.storage import Approval, ApprovalAnswer

if TYPE_CHECKING:
    from pukumahi.tui.thread import ThreadScreen


class ApprovalPrompt(Static, can_focus=True):
    """The question, with its keys: `y` approve once, `a` always allow, `p` always allow the
    pattern it offers, `n` deny. It takes the focus while it is there, so the keys are not typed
    into the reply box."""

    DEFAULT_CSS = """
    ApprovalPrompt { border: round $warning; padding: 0 1; margin: 1 0 0 0; }
    ApprovalPrompt:focus { border: round $success; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("y", "answer('once')", "Approve once"),
        Binding("a", "answer('always')", "Always allow"),
        Binding("p", "answer('always_pattern')", "Always allow pattern"),
        Binding("n", "answer('deny')", "Deny"),
    ]

    def __init__(self, approval: Approval) -> None:
        self.approval = approval
        keys = "   ".join(answer_keys(approval.subject))
        super().__init__(
            f"{describe_approval(approval.subject)}\n{keys}", markup=False, classes="approval"
        )

    async def action_answer(self, answer: ApprovalAnswer) -> None:
        screen: ThreadScreen = self.screen  # type: ignore[assignment]
        await screen.answer_approval(self.approval, answer)
