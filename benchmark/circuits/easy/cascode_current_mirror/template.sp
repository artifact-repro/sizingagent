* Cascode Current Mirror - SKY130
* M1(diode)+M3(cascode diode) = reference side
* M2(mirror)+M4(cascode mirror) = output side
* Rout ≈ gm4 * ro4 * ro2 (much higher than simple mirror)

.lib "{{PDK_LIB}}" tt

.param iref_val = {{Iref}}

Vdd vdd 0 dc 1.8

* Reference current source
Iref vdd nref dc {iref_val}

* M1: bottom reference, diode-connected (gate=drain=n1)
X1 n1 n1 0 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* M3: top reference cascode, diode-connected (gate=drain=nref)
X3 nref nref n1 0 sky130_fd_pr__nfet_01v8 W={{W3}} L={{L3}}

* M2: bottom mirror (gate=n1)
X2 n2 n1 0 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

* M4: top mirror cascode (gate=nref, drain=out)
X4 out nref n2 0 sky130_fd_pr__nfet_01v8 W={{W4}} L={{L4}}

* Output voltage source for measurement
Vout out 0 dc 0.9

.control
* --- Mirror accuracy at Vout=0.9V ---
op
let iout = abs(i(Vout))
let iref_m = {{Iref}}
let mirror_error = abs(iout - iref_m) / iref_m * 100
print mirror_error

* --- Rout via DC sweep ---
dc Vout 0.3 1.5 0.01
let iout_sweep = -i(Vout)
* Numerical derivative at Vout=0.9V (index 60)
let di = iout_sweep[61] - iout_sweep[59]
let dv = 0.02
let gout = abs(di / dv)
let rout_kohm = 1.0 / gout / 1000

* --- Vout_min: min output voltage for 95% accuracy ---
let target_i = 0.95 * iref_m
let vout_min = 0.4
let k = 0
repeat 121
  if iout_sweep[k] >= target_i
    let vout_min = 0.3 + k * 0.01
    let k = 200
  end
  let k = k + 1
end

print mirror_error
print rout_kohm
print vout_min
.endc

.end
