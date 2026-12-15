import numpy as np
import pytest

from solvers import black_scholes, pde, normal_shocks, lsm_price

INPUTS = (100, 105, 0.04, 0.015, 0.3, 2)


@pytest.mark.parametrize("kind", ["call", "put"])
def test_european_pde_matches_all_black_scholes_greeks(kind):
    actual = pde(*INPUTS, kind)
    expected = black_scholes(*INPUTS, kind)
    assert np.all(np.abs(actual - expected) < [0.006, 0.0003, 0.0001, 0.005])


@pytest.mark.parametrize("kind", ["call", "put"])
def test_pde_grid_convergence(kind):
    coarse = pde(*INPUTS, kind, space_steps=600, time_steps=600)
    fine = pde(*INPUTS, kind)
    exact = black_scholes(*INPUTS, kind)
    assert abs(fine[0] - exact[0]) < abs(coarse[0] - exact[0])
    for american in [False, True]:
        a = pde(*INPUTS, kind, american=american, space_steps=800, time_steps=800)
        b = pde(*INPUTS, kind, american=american)
        assert np.all(np.abs(a-b) < [0.01, 0.001, 0.0002, 0.02])


def tree_price(kind, american, steps=1200):
    spot, strike, rate, dividend, vol, maturity = INPUTS
    dt = maturity / steps
    up = np.exp(vol * np.sqrt(dt))
    probability = (np.exp((rate-dividend)*dt) - 1/up) / (up-1/up)
    sign = 1 if kind == "call" else -1
    stock = spot * up**(2*np.arange(steps+1)-steps)
    value = np.maximum(sign*(stock-strike), 0)
    for i in range(steps-1, -1, -1):
        value = np.exp(-rate*dt) * ((1-probability)*value[:-1] + probability*value[1:])
        if american:
            stock = spot * up**(2*np.arange(i+1)-i)
            value = np.maximum(value, np.maximum(sign*(stock-strike), 0))
    return value[0]


@pytest.mark.parametrize("kind", ["call", "put"])
def test_american_pde_against_independent_binomial_tree(kind):
    american = pde(*INPUTS, kind, american=True)[0]
    european = pde(*INPUTS, kind)[0]
    assert american >= european
    assert abs(american-tree_price(kind, True)) < 0.015


def test_put_call_parity():
    call = pde(*INPUTS, "call")[0]
    put = pde(*INPUTS, "put")[0]
    spot, strike, rate, dividend, _, maturity = INPUTS
    assert abs(call-put-spot*np.exp(-dividend*maturity)+strike*np.exp(-rate*maturity)) < .001


def test_no_dividend_american_call_has_no_exercise_premium():
    params = (100, 105, .04, 0, .3, 2)
    european = pde(*params, "call")[0]
    american = pde(*params, "call", american=True)[0]
    assert abs(american-european) < .001


def test_lsm_does_not_exercise_no_dividend_call():
    params = (100, 105, .04, 0, .3, 2)
    shocks = normal_shocks(paths=8000, steps=40, seed=123)
    price, error = lsm_price(*params, "call", shocks)
    expected = black_scholes(*params, "call")[0]
    assert abs(price-expected) < 1e-10
    assert error < 1e-10


def test_normal_shocks_are_antithetic_and_have_separate_pricing_paths():
    shocks = normal_shocks(400, 20)
    assert np.array_equal(shocks[:100], -shocks[100:200])
    assert np.array_equal(shocks[200:300], -shocks[300:])
    assert not np.array_equal(shocks[:100], shocks[200:300])
