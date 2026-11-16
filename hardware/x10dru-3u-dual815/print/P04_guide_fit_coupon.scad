// mm; prototype; Test 1.4 mm wide x 0.6 mm high keel in 2.0 mm waterjet slot before printing sleds.
difference(){union(){translate([0, 0, 0.6]) cube([25, 30, 2.0]);translate([7.3, 0, 0]) cube([1.4, 30, 0.6]);}}
