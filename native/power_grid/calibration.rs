//! Shared junction-to-ambient Foster network, plus incremental local heating.
//! Keep statistical lifetime fits separate from IHP's qualification ceiling.
use super::{Sg13g2Geometry, positive};
use serde::Deserialize;
use serde_json::{Value, json};

pub(super) const KB: f64 = 8.617_333_262e-5;
pub(super) const RATED_K: f64 = 378.15;

impl Sg13g2Geometry {
    // IHP process control §2.14, condition A.af. No via TCR specified.
    pub(super) fn tcr(&self) -> Option<f64> {
        match self {
            Self::Metal1 { .. } => Some(0.0034),
            Self::Metal2 { .. }
            | Self::Metal3 { .. }
            | Self::Metal4 { .. }
            | Self::Metal5 { .. } => Some(0.0035),
            Self::TopMetal1 { .. } => Some(0.0037),
            Self::TopMetal2 { .. } => Some(0.0038),
            _ => None,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Package {
    source: String,
    theta_ja_k_per_w: f64,
    // [elapsed seconds, junction-to-ambient step impedance in K/W]
    foster: Option<Vec<[f64; 2]>>,
    #[serde(default)]
    fit: Vec<[f64; 2]>,
    #[serde(default)]
    check: Vec<[f64; 2]>,
    max_error_k_per_w: f64,
}
struct Pole {
    theta: f64,
    alpha: f64,
    rise: f64,
}
pub(super) struct Network {
    poles: Vec<Pole>,
    pub report: Value,
}
impl Network {
    pub fn advance(&mut self, power: f64) -> f64 {
        self.poles
            .iter_mut()
            .map(|p| {
                p.rise += (power * p.theta - p.rise) * p.alpha;
                p.rise
            })
            .sum()
    }
}

impl Package {
    pub fn fit(&self, dt: f64) -> Result<Network, String> {
        let theta = self.theta_ja_k_per_w;
        if self.source.trim().is_empty() || !positive(theta) || !positive(self.max_error_k_per_w) {
            return Err("Package requires source, positive theta and tolerance".into());
        }
        if let Some(terms) = &self.foster {
            if terms.is_empty()
                || terms.len() > 64
                || !self.fit.is_empty()
                || terms.iter().any(|&[r, tau]| !positive(r) || !positive(tau))
            {
                return Err(
                    "Use 1 to 64 positive Foster [K/W, seconds] pairs without fit samples".into(),
                );
            }
            let total = terms.iter().map(|x| x[0]).sum::<f64>();
            let mut error = (total - theta).abs();
            for &[t, z] in &self.check {
                if !positive(t) || !positive(z) || z > theta {
                    return Err("Invalid Foster check point".into());
                }
                let predicted = terms
                    .iter()
                    .map(|&[r, tau]| -r * (-t / tau).exp_m1())
                    .sum::<f64>();
                error = error.max((predicted - z).abs());
            }
            if error > self.max_error_k_per_w {
                return Err(format!("Foster error {error} K/W exceeds tolerance"));
            }
            return Ok(Network {
                poles: terms
                    .iter()
                    .map(|&[r, tau]| Pole {
                        theta: r,
                        alpha: -(-dt / tau).exp_m1(),
                        rise: 0.,
                    })
                    .collect(),
                report: json!({"source":self.source,"foster":terms,"theta_ja_k_per_w":total,
                    "max_error_k_per_w":error,"check_points":self.check.len()}),
            });
        }
        if self.fit.len() < 2 || self.check.is_empty() {
            return Err("Package requires separate fit/check samples".into());
        }
        let mut tt = 0.;
        let mut ty = 0.;
        let mut last = [0., 0.];
        for &[t, z] in &self.fit {
            if t <= last[0] || z <= last[1] || z >= theta {
                return Err("Package fit requires rising time and impedance below theta".into());
            }
            tt += t * t;
            ty -= t * (-z / theta).ln_1p();
            last = [t, z];
        }
        let tau = tt / ty;
        if !positive(tau) || !positive(tau / theta) {
            return Err("Invalid package time constant".into());
        }
        let mut error: f64 = 0.;
        for &[t, z] in &self.check {
            if !positive(t) || !positive(z) || z > theta || self.fit.iter().any(|x| x[0] == t) {
                return Err("Invalid or reused package check point".into());
            }
        }
        for &[t, z] in self.fit.iter().chain(&self.check) {
            error = error.max((z + theta * (-t / tau).exp_m1()).abs());
        }
        if error > self.max_error_k_per_w {
            return Err(format!("Package fit error {error} K/W exceeds tolerance"));
        }
        Ok(Network {
            poles: vec![Pole {
                theta,
                alpha: -(-dt / tau).exp_m1(),
                rise: 0.,
            }],
            report: json!({"source":self.source,
            "theta_ja_k_per_w":theta,"tau_s":tau,"capacitance_j_per_k":tau/theta,
            "max_error_k_per_w":error,"check_points":self.check.len()}),
        })
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub(super) struct Stress {
    source: String,
    statistic: String,
    // [temperature K, current A through this geometry, hours at the same quantile]
    fit: Vec<[f64; 3]>,
    check: Vec<[f64; 3]>,
    max_error_factor: f64,
    min_life_hours: Option<f64>,
}

pub(super) struct Model {
    pub activation_ev: f64,
    pub current_exponent: f64,
    pub reference_k: f64,
    pub reference_a: f64,
    pub reference_life_hours: f64,
    pub min_life_hours: Option<f64>,
    pub report: Value,
}

impl Stress {
    pub fn fit(&self, limit: f64) -> Result<Model, String> {
        if self.source.trim().is_empty()
            || self.statistic.trim().is_empty()
            || self.fit.len() < 3
            || self.check.is_empty()
            || self.max_error_factor < 1.
            || self.min_life_hours.is_some_and(|h| !positive(h))
        {
            return Err(
                "SG13G2 stress fit requires source, statistic, tolerance and fit/check points"
                    .into(),
            );
        }
        let transform = |[t, i, h]: [f64; 3]| {
            if ![t, i, h].into_iter().all(positive) {
                return Err("Nonpositive stress measurement");
            }
            Ok([(1. / t - 1. / RATED_K) / KB, limit.ln() - i.ln(), h.ln()])
        };
        let rows = self
            .fit
            .iter()
            .copied()
            .map(transform)
            .collect::<Result<Vec<_>, _>>()?;
        let mut mean = [0.; 3];
        for r in &rows {
            for j in 0..3 {
                mean[j] += r[j] / rows.len() as f64;
            }
        }
        let cov = |i: usize, j: usize| {
            rows.iter()
                .map(|r| (r[i] - mean[i]) * (r[j] - mean[j]))
                .sum::<f64>()
        };
        let (xx, yy, xy, xz, yz) = (cov(0, 0), cov(1, 1), cov(0, 1), cov(0, 2), cov(1, 2));
        let det = xx * yy - xy * xy;
        if !positive(det) || det <= 1e-10 * xx * yy {
            return Err("Vary stress temperature and current independently".into());
        }
        let ea = (xz * yy - yz * xy) / det;
        let n = (yz * xx - xz * xy) / det;
        let intercept = mean[2] - ea * mean[0] - n * mean[1];
        let life = intercept.exp();
        if ![ea, n, life].into_iter().all(positive) {
            return Err("Nonphysical stress fit".into());
        }
        let mut error: f64 = 1.;
        for point in &self.check {
            if self.fit.iter().any(|p| p[..2] == point[..2]) {
                return Err("Reused stress check condition".into());
            }
        }
        for &p in self.fit.iter().chain(&self.check) {
            let [x, y, z] = transform(p)?;
            let factor = (intercept + ea * x + n * y - z).abs().exp();
            if !positive(factor) || factor > self.max_error_factor {
                return Err(format!(
                    "Stress fit error factor {factor} exceeds tolerance"
                ));
            }
            error = error.max(factor);
        }
        Ok(Model {
            activation_ev: ea,
            current_exponent: n,
            reference_k: RATED_K,
            reference_a: limit,
            reference_life_hours: life,
            min_life_hours: self.min_life_hours,
            report: json!({"source":self.source,"statistic":self.statistic,"activation_ev":ea,
            "current_exponent":n,"reference_k":RATED_K,"reference_a":limit,"reference_life_hours":life,
            "max_error_factor":error,"check_points":self.check.len()}),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn independent_alcu_benchmark() {
        // Zhang et al., Micromachines 16 (2025) 458, Fig. 10, experimental bars.
        // Ambient temperatures. This test does not supply parameters to the IHP process.
        let stress = Stress {
            source: "https://doi.org/10.3390/mi16040458".into(),
            statistic: "MTTF, 10% resistance increase".into(),
            fit: vec![
                [473.15, 0.0024, 157.5],
                [523.15, 0.0024, 19.2],
                [498.15, 0.00145, 148.8],
                [498.15, 0.0053, 10.1],
            ],
            check: vec![[498.15, 0.0024, 57.6]],
            max_error_factor: 1.20,
            min_life_hours: None,
        };
        let model = stress.fit(0.0024).unwrap();
        let predicted = model.reference_life_hours
            * ((model.activation_ev / KB) * (1. / 498.15 - 1. / RATED_K)).exp();
        println!(
            "AlCu: Ea={} eV n={} held-out={} h",
            model.activation_ev, model.current_exponent, predicted
        );
        assert!((predicted / 57.6 - 1.).abs() < 0.2);
    }
}
