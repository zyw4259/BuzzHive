"""编辑域的错误分类。分类决定后续处理：模型的错误一律降级为模板撰写，不让任务失败。"""


class EditorialError(Exception):
    """编辑域错误的基类。"""


class ModelError(EditorialError):
    """调用模型失败的基类。"""


class ModelNotConfigured(ModelError):
    """没有配置模型。"""


class ModelUnavailable(ModelError):
    """瞬时故障：网络错误、超时、429、5xx，且重试已耗尽。"""


class ModelRejected(ModelError):
    """对方明确拒绝：密钥无效、模型名不对、请求不合法。重试没有意义。"""


class NoMaterial(EditorialError):
    """这个范围、这段时间里没有任何数据，写不出东西。"""


class TypesettingError(EditorialError):
    """稿件排不成报告。排版是确定的，同样的稿件再排一次结果一样，所以不重试。"""


class Superseded(EditorialError):
    """这一版已经不归本次执行所有：租期过了被别的执行器接手，或者已被判为失败。

    迟到的这一次执行应当立即停手，不再写回任何东西，也不再花模型的钱。
    """


class RequestRefused(EditorialError):
    """生成请求不被接受。

    reason 是给程序看的原因：invalid（范围或档期不对）、no_data（那段时间没有数据）、
    limit（超过了生成次数的上限）。入口据此决定怎么回应。
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
