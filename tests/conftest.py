import pytest

from nba_win_estimator import bias_pricing


@pytest.fixture
def certain_bias(monkeypatch):
    """A bias known to be zero. Pricing then equals the empirical distribution of centred residuals."""
    exact = {key: bias_pricing.Prior(0.0, 0.0, 0.0, 7) for key in bias_pricing.season_priors()}
    monkeypatch.setattr(bias_pricing, "season_priors", lambda: exact)
