* NMOS Source Follower (Common Drain Buffer)
* SKY130 130nm — Medium difficulty

.lib "{{PDK_LIB}}" tt

Vdd vdd 0 1.8
Vin vin 0 DC 0.9 AC 1

* Main device
X1 vdd vin vout 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* Current source
X2 vout nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

* Bias
Ibias vdd nbias DC {{Ibias}}
Xbias nbias nbias 0 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

CL vout 0 5p

.control
op
ac dec 100 1 10g

* Gain (near 0dB for source follower)
let gain_vec = vdb(vout)
let gain_db = gain_vec[0]

* Bandwidth: find -3dB point
let bw_mhz = 0
let target_3db = gain_db - 3
let i = 1
while i < length(gain_vec) - 1
  if gain_vec[i-1] > target_3db & gain_vec[i] <= target_3db
    let bw_mhz = frequency[i] / 1e6
  end
  let i = i + 1
end

let power_uw = abs(@ibias[current]) * 1.8 * 1e6

print gain_db bw_mhz power_uw

.endc
.end
