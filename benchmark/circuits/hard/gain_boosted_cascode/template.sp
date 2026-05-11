* Gain-Boosted (Regulated) Cascode Amplifier - SKY130
* Main cascode: M1 input NMOS + M2 NMOS cascode, PMOS current-source load (M5).
* Gain-boost auxiliary amp (M3, M4): a PMOS-input diff pair around M2's
* drain senses n1 (source of M2) against a reference Vref, drives M2's gate
* to regulate n1 at Vref → output impedance at M2 boosted by gain of aux.
* Result: very high single-stage intrinsic gain (ideally > gm * (gm*ro)^2).
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8

Vdd vdd 0 {vdd_val}

* Main-path inputs
Vin vin 0 DC {{Vbias_in}} AC 1
Vref vref 0 DC {{Vref}}
Vbp vbp 0 DC {{Vbp}}
Vbcasc_fix vb_cas_fix 0 DC {{Vcasc_fix}}

* M1: input NMOS, CS
X1 n1 vin 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* M2: NMOS cascode whose gate is driven by auxiliary amp output (naux)
X2 vout naux n1 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

* Auxiliary amplifier: PMOS-input diff pair (M3, M4) + diode-PMOS load mirror
* Inputs: M3 gate = n1 (sensed voltage), M4 gate = vref
* Tail: M_aux_tail (NMOS) biased by Vb_cas_fix
* Loads: NMOS current mirror M_ldiode/M_lmir at top — swap to NMOS for simplicity
X_aux_tail aux_tail vb_cas_fix 0 0 sky130_fd_pr__nfet_01v8 W={{W_aux_tail}} L={{L_aux_tail}}

* PMOS input pair: sources go to VDD via a PMOS current source? To keep
* simple we tie sources of the pair to aux_tail through a PMOS follower.
* Simpler: use an NMOS-input aux pair with sources at aux_tail.
X3 naux n1 aux_tail 0 sky130_fd_pr__nfet_01v8 W={{W_aux}} L={{L_aux}}
X4 n_aux_diode vref aux_tail 0 sky130_fd_pr__nfet_01v8 W={{W_aux}} L={{L_aux}}

* Aux loads: PMOS mirror (diode on n_aux_diode, mirror at naux)
X5 n_aux_diode n_aux_diode vdd vdd sky130_fd_pr__pfet_01v8 W={{W_aux_load}} L={{L_aux_load}}
X6 naux n_aux_diode vdd vdd sky130_fd_pr__pfet_01v8 W={{W_aux_load}} L={{L_aux_load}}

* Main load: PMOS current source at vout
X_load vout vbp vdd vdd sky130_fd_pr__pfet_01v8 W={{W_load}} L={{L_load}}

CL vout 0 1p

.control
op
print v(vout)
print v(n1)
print v(naux)
let i_vdd = abs(i(Vdd))
let power_uw = i_vdd * 1.8 * 1e6
print power_uw

ac dec 200 1 10G
let vout_mag = vm(vout)
let gain_db = 20 * log(vout_mag[0]) / log(10)

let gain_lin = vout_mag[0]
let bw3db_target = gain_lin / sqrt(2)
let bw_hz = 0
let found = 0
let idx = 1
while idx < length(frequency) - 1
  if vout_mag[idx-1] >= bw3db_target & vout_mag[idx] < bw3db_target & found = 0
    let bw_hz = frequency[idx]
    let found = 1
  end
  let idx = idx + 1
end
let bw_mhz = bw_hz / 1e6

print gain_db
print bw_mhz
.endc

.end
