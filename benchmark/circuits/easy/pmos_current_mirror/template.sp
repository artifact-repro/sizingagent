* Simple PMOS Current Mirror - SKY130
* M1: reference PMOS (diode-connected)
* M2: mirror PMOS
* Used as current source (sources current from VDD to output)
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param iref_val = {{Iref}}

Vdd vdd 0 {vdd_val}

* Reference current sink from nref to GND
Iref nref 0 {iref_val}

* M1: reference PMOS (diode-connected): drain=nref, gate=nref, source=vdd, bulk=vdd
X1 nref nref vdd vdd sky130_fd_pr__pfet_01v8 W={{W1}} L={{L1}}

* M2: mirror PMOS: drain=nout, gate=nref, source=vdd, bulk=vdd
X2 nout nref vdd vdd sky130_fd_pr__pfet_01v8 W={{W2}} L={{L2}}

* Output node voltage source for sweep (sweeps output voltage)
Vsweep nout 0 0.9

.control
* DC sweep of output voltage 0 to 1.8V
dc Vsweep 0 1.8 0.01

let iout = abs(i(Vsweep))
let n = length(iout)

* Mirror current at Vds=0.9V (output at 0.9V means Vds_PMOS = 1.8-0.9 = 0.9V)
let iout_at_0p9 = iout[90]
print iout_at_0p9

* Vout_max: largest Vout where Iout >= 95% of mirrored value
* For PMOS, the mirror is in saturation when Vout is LOW (Vds_p large)
* So we need Vout_max at the high end - largest Vout where Iout_p is still saturated
let iout_sat = iout[10]
let found = 0
let vout_max = 0
let idx = n - 1
while idx > 0
  if iout[idx] >= 0.95 * iout_sat & found = 0
    let vout_max = idx * 0.01
    let found = 1
  end
  let idx = idx - 1
end
print vout_max

* Output resistance at Vout = 0.9V
let di = iout[91] - iout[89]
let rout_kohm = 0.02 / abs(di) / 1000
print rout_kohm

.endc

.end
