* Simple NMOS Current Mirror - SKY130
.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param iref_val = {{Iref}}

* Supply
Vdd vdd 0 {vdd_val}

* Reference current source (ideal)
Iref vdd nref {iref_val}

* Reference transistor (diode-connected)
X1 nref nref 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* Mirror transistor
X2 nout nref 0 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

* Output node voltage source for sweep
Vsweep nout 0 0.9

.control
* --- DC sweep of output voltage ---
dc Vsweep 0 1.8 0.01

let iout = abs(i(Vsweep))
let n = length(iout)

* Print mirror output current at Vds=0.9V (index 90) for post-processing
let iout_at_0p9 = iout[90]
print iout_at_0p9

* Vout_min: smallest Vds where Iout >= 95% of saturated value
let iout_sat = iout[90]
let found = 0
let vout_min = 1.8
let idx = 0
while idx < n
  if iout[idx] >= 0.95 * iout_sat & found = 0
    let vout_min = idx * 0.01
    let found = 1
  end
  let idx = idx + 1
end
print vout_min

* Output resistance: dV/dI at Vds = 0.9V
let di = iout[91] - iout[89]
let rout_kohm = 0.02 / abs(di) / 1000
print rout_kohm

.endc

.end
