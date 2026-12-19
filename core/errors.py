# -*- coding: utf-8 -*-
"""Errors that carry what the person should do next."""


class ModelInputError(ValueError):
    """Unusable model input; ``message`` says what is wrong, ``next_action`` what to do.

    ``str(error)`` joins both, so a message bar shows the whole advice; the API returns
    them separately as ``message`` and ``next_action``.
    """

    def __init__(self, message, next_action):
        super().__init__(f"{message}{next_action}")
        self.message = message
        self.next_action = next_action
