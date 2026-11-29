from multi_asset_strategy import market_maker


def on_step(obs):
    return market_maker(obs)
