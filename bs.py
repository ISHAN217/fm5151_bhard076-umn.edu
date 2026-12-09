"""Black–Scholes price and Greeks for a dividend-paying stock."""
import numpy as np
from scipy.stats import norm


def payoff(spot, strike, kind):
    if kind == "call":
        return np.maximum(spot - strike, 0)
    if kind == "put":
        return np.maximum(strike - spot, 0)
    raise ValueError("kind must be 'call' or 'put'")


def black_scholes(spot, strike, rate, yield_, vol, time, kind):
    """Return price, delta, gamma and annual calendar theta for time > 0."""
    if kind not in ("call", "put") or time <= 0:
        raise ValueError("Use call or put with positive time to expiry")

    sign = 1 if kind == "call" else -1
    root_time = np.sqrt(time)
    d1 = (np.log(spot/strike) + (rate-yield_+vol**2/2)*time) / (vol*root_time)
    d2 = d1 - vol*root_time
    stock_pv = spot*np.exp(-yield_*time)
    strike_pv = strike*np.exp(-rate*time)
    price = sign*(stock_pv*norm.cdf(sign*d1) - strike_pv*norm.cdf(sign*d2))
    delta = sign*np.exp(-yield_*time)*norm.cdf(sign*d1)
    gamma = np.exp(-yield_*time)*norm.pdf(d1)/(spot*vol*root_time)
    theta = -stock_pv*norm.pdf(d1)*vol/(2*root_time)
    theta += sign*(yield_*stock_pv*norm.cdf(sign*d1) - rate*strike_pv*norm.cdf(sign*d2))
    return price, delta, gamma, theta
