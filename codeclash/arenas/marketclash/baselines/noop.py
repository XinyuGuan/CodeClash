"""Reference bot: never trades. Its PnL is exactly zero, which anchors the score scale."""


def on_step(obs):
    return []
