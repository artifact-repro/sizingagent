* 3-Stage Ring Oscillator - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* Stage 1
X1p n2 n1 vdd vdd sky130_fd_pr__pfet_01v8 W={{Wp}} L={{Lp}}
X1n n2 n1 0 0 sky130_fd_pr__nfet_01v8 W={{Wn}} L={{Ln}}

* Stage 2
X2p n3 n2 vdd vdd sky130_fd_pr__pfet_01v8 W={{Wp}} L={{Lp}}
X2n n3 n2 0 0 sky130_fd_pr__nfet_01v8 W={{Wn}} L={{Ln}}

* Stage 3 (feeds back to n1)
X3p n1 n3 vdd vdd sky130_fd_pr__pfet_01v8 W={{Wp}} L={{Lp}}
X3n n1 n3 0 0 sky130_fd_pr__nfet_01v8 W={{Wn}} L={{Ln}}

* Initial condition to kick-start oscillation
.ic v(n1)=0 v(n2)=1.8 v(n3)=0

.control
tran 0.005n 30n uic

* Find oscillation frequency from last rising edges on n1
let vmid = 0.9
let t1 = 0
let t2 = 0
let nfound = 0
let idx = length(time) - 2

while idx > 100 & nfound < 2
  if v(n1)[idx-1] < vmid & v(n1)[idx] >= vmid
    if nfound = 0
      let t1 = time[idx]
    end
    if nfound = 1
      let t2 = time[idx]
    end
    let nfound = nfound + 1
  end
  let idx = idx - 1
end

* Frequency
let period = t1 - t2
let freq_ghz = 1 / period / 1e9

* Power: estimate from dynamic switching
* P = alpha * CL * VDD^2 * f * N_stages + P_short_circuit
* Approximate: just use total charge from Vdd
* Since we can't easily measure avg current in control block,
* use rough estimate: P ~ 3 * Wp * Lp * Cox * VDD^2 * f
* Better: compute from device widths
* Dynamic power estimate: P ~ 6 * W_avg * f * VDD^2 (simplified)
let w_avg = ({{Wp}} + {{Wn}}) / 2
let power_uw = 6 * w_avg * 1e6 * freq_ghz * 0.5

print freq_ghz
print power_uw

.endc

.end
