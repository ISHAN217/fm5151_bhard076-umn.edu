"""Finite differences and least-squares Monte Carlo for vanilla options."""
import numpy as np
from scipy.linalg import solve_banded
from scipy.stats import norm


def payoff(spot, strike, kind):
    if kind == "call":
        return np.maximum(np.asarray(spot) - strike, 0)
    if kind == "put":
        return np.maximum(strike - np.asarray(spot), 0)
    raise ValueError("kind must be call or put")


def black_scholes(spot, strike, rate, dividend, volatility, maturity, kind):
    payoff(spot, strike, kind)
    if maturity <= 0:
        raise ValueError("Use positive remaining maturity")
    sign = 1 if kind == "call" else -1
    root = np.sqrt(maturity)
    d1 = (np.log(np.asarray(spot) / strike)
          + (rate - dividend + volatility**2 / 2) * maturity) / (volatility * root)
    d2 = d1 - volatility * root
    stock_pv = spot * np.exp(-dividend * maturity)
    strike_pv = strike * np.exp(-rate * maturity)
    price = sign * (stock_pv * norm.cdf(sign * d1) - strike_pv * norm.cdf(sign * d2))
    delta = sign * np.exp(-dividend * maturity) * norm.cdf(sign * d1)
    gamma = np.exp(-dividend * maturity) * norm.pdf(d1) / (spot * volatility * root)
    theta = -stock_pv * norm.pdf(d1) * volatility / (2 * root)
    theta += sign * (dividend * stock_pv * norm.cdf(sign * d1)
                     - rate * strike_pv * norm.cdf(sign * d2))
    return np.array([price, delta, gamma, theta])


def pde(spot, strike, rate, dividend, volatility, maturity, kind,
        american=False, space_steps=2400, time_steps=4800):
    """Return price, delta, gamma and annual calendar theta."""
    if min(spot, strike, volatility, maturity) <= 0:
        raise ValueError("Spot, strike, volatility and maturity must be positive")
    if space_steps < 20 or time_steps < 2:
        raise ValueError("Use at least 20 space steps and two time steps")
    x = np.linspace(-3, 3, space_steps + 1)
    stock = strike * np.exp(x)
    if not stock[1] < spot < stock[-2]:
        raise ValueError("Spot must lie inside the numerical grid")
    dx = x[1] - x[0]
    dt = maturity / time_steps
    drift = rate - dividend - volatility**2 / 2
    left = dt * (volatility**2 / (2 * dx**2) - drift / (2 * dx))
    right = dt * (volatility**2 / (2 * dx**2) + drift / (2 * dx))
    diagonal = 1 + left + right + rate * dt
    if min(left, right) < 0:
        raise ValueError("Refine the stock grid for these parameters")
    matrix = np.zeros((3, space_steps - 1))
    matrix[0, 1:] = -right
    matrix[1] = diagonal
    matrix[2, :-1] = -left
    exercise = payoff(stock, strike, kind)
    value = exercise.copy()

    for step in range(1, time_steps + 1):
        previous = value.copy()
        tau = step * dt
        boundaries = payoff(stock[[0, -1]] * np.exp(-dividend * tau),
                            strike * np.exp(-rate * tau), kind)
        if american:
            boundaries = np.maximum(boundaries, exercise[[0, -1]])
        rhs = previous[1:-1].copy()
        rhs[0] += left * boundaries[0]
        rhs[-1] += right * boundaries[1]
        interior = solve_banded((1, 1), matrix, rhs)

        if american:
            for _ in range(100):
                residual = diagonal * interior - rhs
                residual[1:] -= left * interior[:-1]
                residual[:-1] -= right * interior[1:]
                active = interior - exercise[1:-1] < residual
                policy_matrix = matrix.copy()
                policy_rhs = rhs.copy()
                policy_matrix[1, active] = 1
                policy_matrix[0, 1:] = np.where(active[:-1], 0, -right)
                policy_matrix[2, :-1] = np.where(active[1:], 0, -left)
                policy_rhs[active] = exercise[1:-1][active]
                updated = solve_banded((1, 1), policy_matrix, policy_rhs)
                change = np.max(np.abs(updated - interior))
                interior = updated
                if change < 1e-10:
                    break
            else:
                raise RuntimeError("American exercise policy failed to converge")

        value[1:-1] = interior
        value[[0, -1]] = boundaries

    vx = (value[2:] - value[:-2]) / (2 * dx)
    vxx = (value[2:] - 2 * value[1:-1] + value[:-2]) / dx**2
    price = np.interp(spot, stock, value)
    delta = np.interp(spot, stock[1:-1], vx / stock[1:-1])
    gamma = np.interp(spot, stock[1:-1], (vxx - vx) / stock[1:-1]**2)
    theta = np.interp(spot, stock, (previous - value) / dt)
    return np.array([price, delta, gamma, theta])


def normal_shocks(paths=160000, steps=100, seed=42):
    """Independent training/pricing sets, with antithetic pairs in each."""
    if paths < 40 or paths % 4:
        raise ValueError("Path count must be a multiple of four, at least 40")
    rng = np.random.default_rng(seed)
    train = rng.standard_normal((paths // 4, steps))
    pricing = rng.standard_normal((paths // 4, steps))
    return np.concatenate([train, -train, pricing, -pricing])


def lsm_price(spot, strike, rate, dividend, volatility, maturity, kind, shocks):
    """Out-of-sample LSM price with a European control variate."""
    if maturity <= 0 or min(spot, strike, volatility) <= 0:
        raise ValueError("Use positive model inputs")
    paths, steps = shocks.shape
    if paths % 4 or steps < 2:
        raise ValueError("Use normal_shocks to construct the simulation")
    dt = maturity / steps
    discount = np.exp(-rate * dt)
    stock = spot * np.exp(np.cumsum(
        (rate - dividend - volatility**2 / 2) * dt
        + volatility * np.sqrt(dt) * shocks, axis=1))
    terminal = payoff(stock[:, -1], strike, kind)
    cashflow = terminal.copy()
    training = np.arange(paths) < paths // 2

    for t in range(steps - 2, -1, -1):
        cashflow *= discount
        exercise = payoff(stock[:, t], strike, kind)
        itm = exercise > 0
        fit = itm & training
        if fit.sum() < 3:
            continue
        x = stock[:, t] / strike - 1
        coefficients = np.polynomial.polynomial.polyfit(x[fit], cashflow[fit], 2)
        continuation = np.polynomial.polynomial.polyval(x[itm], coefficients)
        remaining = (steps - t - 1) * dt
        european = black_scholes(stock[itm, t], strike, rate, dividend,
                                  volatility, remaining, kind)[0]
        take = np.flatnonzero(itm)[exercise[itm] > np.maximum(continuation, european)]
        cashflow[take] = exercise[take]

    european = black_scholes(spot, strike, rate, dividend, volatility, maturity, kind)[0]
    premium = discount * cashflow[~training] - np.exp(-rate * maturity) * terminal[~training]
    pairs = (premium[:paths // 4] + premium[paths // 4:]) / 2
    value = max(float(payoff(spot, strike, kind)), float(european + pairs.mean()))
    standard_error = pairs.std(ddof=1) / np.sqrt(len(pairs))
    return value, standard_error


def lsm(spot, strike, rate, dividend, volatility, maturity, kind, shocks,
        spot_bump=4.0, time_bump=1/52):
    """Central-difference Greeks with common random numbers."""
    if spot <= spot_bump or maturity <= time_bump:
        raise ValueError("Bumps must be smaller than spot and maturity")
    def price(s, t):
        return lsm_price(s, strike, rate, dividend, volatility, t, kind, shocks)[0]
    middle = price(spot, maturity)
    up = price(spot + spot_bump, maturity)
    down = price(spot - spot_bump, maturity)
    delta = (up - down) / (2 * spot_bump)
    gamma = (up - 2 * middle + down) / spot_bump**2
    theta = (price(spot, maturity - time_bump)
             - price(spot, maturity + time_bump)) / (2 * time_bump)
    return np.array([middle, delta, gamma, theta])
