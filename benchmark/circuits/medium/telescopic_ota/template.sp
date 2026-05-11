* Telescopic Cascode OTA - SKY130
* NMOS diff pair + NMOS cascode + PMOS cascode load + self-biased
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param ibias_val = {{Ibias}}

Vdd vdd 0 {vdd_val}
Ibias vdd nbias {ibias_val}

* === Bias chain ===
* NMOS bias (diode, generates Vgs_n for tail)
Xnb nbias nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W9}} L={{L9}}

* Tail current source
X9 ntail nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W9}} L={{L9}}

* NMOS cascode bias: stack 2 diode-connected NMOS to get Vcn ~ 2*Vgs_n
Xncb1 vcn_node vcn_node 0 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}
Xncb2 vcn vcn vcn_node 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}
Incb vdd vcn {ibias_val}

* PMOS bias (diode, generates Vsg_p for PMOS load)
Xpb1 vpb vpb vdd vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}
Ipb1 vpb 0 {ibias_val}

* PMOS cascode bias: stack 2 diode-connected PMOS
Xpcb1 vcp_node vcp_node vdd vdd sky130_fd_pr__pfet_01v8 W={{W7}} L={{L7}}
Xpcb2 vcp vcp vcp_node vdd sky130_fd_pr__pfet_01v8 W={{W7}} L={{L7}}
Ipcb vcp 0 {ibias_val}

* === Signal path ===
* Input differential pair (NMOS)
X1 nd1 vinm ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}
X2 nd2 vinp ntail 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* NMOS cascode
X3 nc1 vcn nd1 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}
X4 vout vcn nd2 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}

* PMOS load (current mirror)
X5 np1 vpb vdd vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}
X6 np2 vpb vdd vdd sky130_fd_pr__pfet_01v8 W={{W5}} L={{L5}}

* PMOS cascode
X7 nc1 nc1 np1 vdd sky130_fd_pr__pfet_01v8 W={{W7}} L={{L7}}
X8 vout nc1 np2 vdd sky130_fd_pr__pfet_01v8 W={{W7}} L={{L7}}

* Output load
CL vout 0 5p

* Input bias
.param vcm = 0.9
Vicm vinp 0 {vcm}
Vinm vinm vinp 0

.control
op

* Power: tail(2*Ibias) + 3 bias branches(3*Ibias) = 5*Ibias
let power_uw = 5.0 * ibias_val * vdd_val * 1e6

* --- AC analysis ---
alter Vinm ac = 1
ac dec 200 1 10G

let vout_mag = vm(vout)
let vout_ph = vp(vout)

* DC gain
let gain_db = 20 * log(vout_mag[0]) / log(10)

* GBW and phase margin
let gbw_hz = 0
let pm_deg = 0
let found = 0
let idx = 1
while idx < length(frequency) - 1
  if vout_mag[idx-1] >= 1.0 & vout_mag[idx] < 1.0 & found = 0
    let gbw_hz = frequency[idx]
    let pm_deg = 180.0 + vout_ph[idx]
    if pm_deg > 180
      let pm_deg = pm_deg - 360
    end
    let found = 1
  end
  let idx = idx + 1
end
let gbw_mhz = gbw_hz / 1e6

print gain_db
print gbw_mhz
print pm_deg
print power_uw

.endc

.end
