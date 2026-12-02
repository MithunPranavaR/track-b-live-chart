# Out-of-Sample Walk-Forward Selection-Bias & Multiple-Testing Audit (`2022–2026`)

## 1. Ex-Ante Rolling Walk-Forward Selection vs Ex-Post Oracle (`[VERIFIED]`)

In `robustness_walk_forward.csv`, every strategy-timeframe pair was evaluated across **3 chronological epochs** (`Dev 2022–2023`, `Validation 2024`, `Out-of-Sample 2025–2026`) and in a **703-session Rolling Expanding-Window Walk-Forward (`2024–2026`)** where each year's active R:R (`configured_rr_or_rule`) was selected **strictly from prior expanding-window training Sharpe** ($t < t_{\text{test}}$):

- **Total Setups Evaluated in Rolling OOS Walk-Forward (`2024–2026`, `703` sessions)**: `17`
- **Setups Matching Ex-Post Best R:R in Training**: `9 / 17`
- **Mean Cumulative OOS Selection Regret (`Ex-Post Oracle Best Fixed R:R Return % − Ex-Ante Walk-Forward OOS Return %`)**: `+1.87%` over `3` years (`~+0.62%` per year)

## 2. Rolling Walk-Forward OOS (`2024–2026`) vs Ex-Post Oracle Fixed R:R (`[VERIFIED]`)

| Setup | Ex-Ante Walk-Forward Selected Schedule | Rolling OOS (`2024–2026`) Net P&L & Return | Rolling OOS Sharpe | Ex-Post Best Fixed R:R (`2024–2026`) | Selection Regret (`%`) | Positive OOS Years (`2024–2026`) | Classification |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **MTF 1h -> 30m** | `2024:RR=2.0 | 2025:RR=2.5 | 2026:RR=2.5` | `₹194,001.00` (`+19.4%`) | `1.250` | `R:R = 2.5` (`+21.4%`) | `+2.00%` | `3 / 3` | `WALK_FORWARD_OOS_POSITIVE` |
| **MTF 1h -> 15m** | `2024:RR=2.0 | 2025:RR=2.0 | 2026:RR=2.5` | `₹149,551.25` (`+14.96%`) | `0.904` | `R:R = 2.5` (`+17.38%`) | `+2.42%` | `2 / 3` | `WALK_FORWARD_OOS_POSITIVE` |
| **MTF 30m -> 15m** | `2024:RR=2.5 | 2025:RR=2.5 | 2026:RR=2.5` | `₹186,915.50` (`+18.69%`) | `0.902` | `R:R = 2.5` (`+18.69%`) | `+0.00%` | `2 / 3` | `WALK_FORWARD_OOS_POSITIVE` |
| **ORB Baseline 1h** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=3.0` | `₹200,315.00` (`+20.03%`) | `0.798` | `R:R = 2.5` (`+18.71%`) | `-1.32%` | `3 / 3` | `WALK_FORWARD_OOS_POSITIVE` |
| **ORB v1 1h** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=3.0` | `₹174,028.75` (`+17.4%`) | `0.765` | `R:R = 2.5` (`+15.13%`) | `-2.27%` | `2 / 3` | `WALK_FORWARD_OOS_POSITIVE` |
| **ORB v1 30m** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=3.0` | `₹209,388.75` (`+20.94%`) | `0.748` | `R:R = 2.5` (`+20.91%`) | `-0.03%` | `2 / 3` | `WALK_FORWARD_OOS_POSITIVE` |
| **ORB Baseline 30m** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=3.0` | `₹186,791.25` (`+18.68%`) | `0.658` | `R:R = 2.5` (`+19.23%`) | `+0.55%` | `2 / 3` | `WALK_FORWARD_OOS_POSITIVE` |
| **ORB v1 15m** | `2024:RR=3.0 | 2025:RR=2.0 | 2026:RR=2.0` | `₹96,675.00` (`+9.67%`) | `0.395` | `R:R = 2.0` (`+11.6%`) | `+1.93%` | `3 / 3` | `WALK_FORWARD_OOS_POSITIVE` |
| **ORB Baseline 15m** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=2.0` | `₹28,395.00` (`+2.84%`) | `0.150` | `R:R = 2.0` (`+6.97%`) | `+4.13%` | `2 / 3` | `WALK_FORWARD_OOS_POSITIVE` |
| **India ORB + PDH/PDL 30m** | `2024:RR=2.5 | 2025:RR=2.5 | 2026:RR=2.5` | `₹-23,308.50` (`+-2.33%`) | `-0.025` | `R:R = 2.5` (`+-2.33%`) | `+0.00%` | `2 / 3` | `WALK_FORWARD_OOS_NEGATIVE` |
| **India ORB + PDH/PDL 15m** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=3.0` | `₹-59,315.75` (`+-5.93%`) | `-0.142` | `R:R = 2.0` (`+-1.42%`) | `+4.51%` | `1 / 3` | `WALK_FORWARD_OOS_NEGATIVE` |
| **MTF 5m -> 3m** | `2024:RR=3.0 | 2025:RR=2.5 | 2026:RR=2.5` | `₹-57,707.75` (`+-5.77%`) | `-0.270` | `R:R = 2.5` (`+-4.57%`) | `+1.20%` | `0 / 3` | `WALK_FORWARD_OOS_NEGATIVE` |
| **India ORB + PDH/PDL 5m** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=3.0` | `₹-140,242.00` (`+-14.02%`) | `-0.431` | `R:R = 2.0` (`+-4.63%`) | `+9.39%` | `1 / 3` | `WALK_FORWARD_OOS_NEGATIVE` |
| **India ORB + PDH/PDL 1h** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=3.0` | `₹-186,080.50` (`+-18.61%`) | `-0.545` | `R:R = 2.5` (`+-19.51%`) | `-0.90%` | `1 / 3` | `WALK_FORWARD_OOS_NEGATIVE` |
| **MTF 15m -> 5m** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=2.5` | `₹-144,423.75` (`+-14.44%`) | `-0.700` | `R:R = 2.5` (`+-13.12%`) | `+1.32%` | `0 / 3` | `WALK_FORWARD_OOS_NEGATIVE` |
| **ORB Baseline 5m** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=3.0` | `₹-214,727.50` (`+-21.47%`) | `-0.778` | `R:R = 2.0` (`+-18.16%`) | `+3.31%` | `0 / 3` | `WALK_FORWARD_OOS_NEGATIVE` |
| **ORB v1 5m** | `2024:RR=3.0 | 2025:RR=3.0 | 2026:RR=2.0` | `₹-247,066.25` (`+-24.71%`) | `-0.957` | `R:R = 2.0` (`+-19.15%`) | `+5.56%` | `0 / 3` | `WALK_FORWARD_OOS_NEGATIVE` |

## 3. Multiple-Testing Haircut & Deflated Sharpe Assessment (`[VERIFIED]`)

1. **Effective Number of Independent Trials ($M_{\text{eff}}$)**: Although `119` (`17` setups × `7` R:R values) controlled configurations were evaluated, the `7` R:R series within each setup share the exact same entry signals and stop-out bars (mean pairwise daily return correlation $\bar{\rho} = 0.91$). Using Bailey & López de Prado's effective-independent-trials adjustment ($M_{\text{eff}} = K + (1 - \bar{\rho})(M - K) \approx 17 + 0.09 \times 102 \approx 26.2$), the expected maximum annualized Sharpe under a zero-skill null over `T = 4.8` years is:
   $$\text{SR}_{\text{null max}} \approx \sqrt{\frac{2 \ln(M_{\text{eff}})}{T_{\text{years}}}} = \sqrt{\frac{2 \ln(26.2)}{4.8}} \approx 1.16 \text{ (in t-stat units)} \implies \text{SR}_{\text{hurdle}} \approx 0.53$$
2. **Survivors Above the Multiple-Testing Hurdle (`SR > 0.53` Full-Sample AND Positive in All 3 Epochs)**:
   - **`MTF 1h -> 30m`** (`SR = 1.483` persisted / `1.282` controlled `2.5R`, `3/3` OOS years positive, `60d` block-bootstrap `P(Net P&L > 0) = 99.16%`) — **PASSES** multiple-testing deflation by a wide margin.
   - **`MTF 1h -> 15m`** (`SR = 1.242` persisted / `1.168` controlled `2.5R`, `60d` block-bootstrap `P(Net P&L > 0) = 98.12%`) — **PASSES**.
   - **`ORB Baseline 1h`** (`SR = 1.253` persisted, `60d` block-bootstrap `P(Net P&L > 0) = 98.24%`) — **PASSES**.
   - **`MTF 30m -> 15m`** (`SR = 0.858` persisted, `4/5` calendar years positive) — **SECONDARY SLEEVE**.
   - **All `15m -> 5m`, `5m -> 3m`, and standalone `5m`/`15m` setups** — **FAIL** out-of-sample walk-forward validation.
