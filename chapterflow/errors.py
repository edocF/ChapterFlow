"""应用主动生成、可直接向用户展示的错误；禁止包含凭据或第三方原始响应。"""


class UserFacingError(RuntimeError):
    pass


class UserFacingValueError(ValueError):
    pass
