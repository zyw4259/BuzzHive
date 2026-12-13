"""没有配置模型时注入的空对象。

一调用就抛「未配置」，撰稿随即降级为模板撰写。有了它，用例里不需要「配了没有」的分支。
"""

from collections.abc import Callable, Sequence

from buzzhive.editorial.application.ports import ChatMessage, Completion
from buzzhive.editorial.domain.errors import ModelNotConfigured


class UnconfiguredModel:
    @property
    def name(self) -> str:
        return ""

    async def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        max_tokens: int,
        on_text: Callable[[str], None] | None = None,
    ) -> Completion:
        raise ModelNotConfigured("没有配置模型")
