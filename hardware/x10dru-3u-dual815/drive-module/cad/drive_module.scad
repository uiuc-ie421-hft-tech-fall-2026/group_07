// Drive module C2. Supported eight-drive bay; prototype, not an OEM clone.
// OpenSCAD: select part, F6 render, export STL. Millimetres.
part="bank"; // bank, empty_bay, assembly, sled, handle, latch, cassette, optical_cap, keeper, side_left, side_right, bp_support, bp_clip
angle=0; // 0 closed, 60 ejecting, 65 disengaging. Use <=60 for captured-pin study.
show_drive=true;
show_backplanes=true;
show_sleds=true;
$fn=48;
pitch=107.95; // Scaled OEM drawing estimates 108.0 +/-1.5 mm.
row_pitch=53;
bank_w=4*pitch;
cage_h=45.5;
bar_t=3.175;
bar_w=19.05;
bp_y=174; // Adjustable mating plane: 169..178 mm. Actual seating depth not validated.
bp_z=6;
bp_w=422.603;
bp_h=29.183;
bp_x=(bank_w-bp_w)/2;
bp_posts=[18,210,418];
assert(bp_y>=169 && bp_y<=178,"Backplane adjustment range is 169..178 mm");
SW=104.35; wall=1.0; length=166; cage_length=168;
rail_clearance=.30; // each side; cassette walls 1.5 mm
sled_x=1.5+rail_clearance;
sled_z=2.5; // Carrier rests on the 2.5 mm guide rails.
hx=14; hy=-7; pin_dx=6; pin_dy=2;
stroke=4; // connector disengagement travel is UNVERIFIED
assert(angle>=0 && angle<=65,"Prototype angle must be between 0 and 65 degrees");
function travel(a)=stroke*(1-cos(a))/(1-cos(60));
function track(a)=let(y=pin_dy+travel(a)) [pin_dx*cos(a)-y*sin(a),pin_dx*sin(a)+y*cos(a)];
module bore_y(x,y,z,d,l){translate([x,y,z])rotate([-90,0,0])cylinder(d=d,h=l);}
module bore_x(x,y,z,d,l){translate([x,y,z])rotate([0,90,0])cylinder(d=d,h=l);}
module optical_channels(){
 difference(){
  translate([SW-12,4,33])cube([12,163,5]);
  for(x=[SW-9,SW-4])translate([x-1.2,3.9,34])cube([2.4,163.2,4.1]);
 }
 for(y=[40,130])translate([SW-wall,y,15])cube([wall,4,18]);
}
module sled(){
 difference(){
  union(){
   translate([0,0,0])cube([SW,4,42]);
   for(x=[0,SW-wall])translate([x,4,0])cube([wall,162,16]);
   for(x=[0,SW-7])translate([x,4,0])cube([7,162,4]);
   for(y=[26,126])translate([0,y,0])cube([SW,6,2]);
   // Captured vertical pivot: metal M3 pin, upper and lower ears.
   for(z=[0,38.5]){
    translate([hx,hy,z])cylinder(r=3.5,h=3.5);
    translate([hx-3.5,hy,z])cube([7,11,3.5]);
   }
   optical_channels();
   translate([90,-7,5])cube([4,7,2]); // closed-handle rotational stop
  }
  translate([18,-.1,5])cube([76,4.2,27]);
  // Clear the entire circular cam sweep from the stationary front frame.
  translate([hx,hy,33.5])cylinder(r=13.5,h=5);
  translate([hx,hy,-.1])cylinder(d=3.2,h=42.2);
  for(x=[SW-9,SW-4])bore_y(x,-.1,35.2,2.4,4.2);
  for(y=[16+28.5,16+130.1])bore_x(-.1,y,10.35,3.8,SW+.2);
  for(z=[5,30])bore_y(100,-.1,z,2.4,4.2);
 }
}
module handle(){
 difference(){
  union(){
   // Ventilated moving face, no overlapping stationary mesh.
   translate([0,-3,5])cube([80,3,29]);
   translate([0,-3,30])cube([80,5,4]);
   translate([0,0,4])cylinder(r=3,h=30);
   translate([0,0,34])cylinder(r=13,h=4);
  }
  translate([0,0,3.9])cylinder(d=3.2,h=34.2);
  for(c=[0:5])for(r=[0:3])translate([6+c*11.7,-3.1,8+r*5.5])cube([10,3.2,4]);
  // Open-ended captured cam slot, constructed from the prescribed translation.
  for(a=[0:1:64])hull(){
   translate(concat(track(a),[33.9]))cylinder(d=3.5,h=4.2);
   translate(concat(track(a+1),[33.9]))cylinder(d=3.5,h=4.2);
  }
  q=track(65);
  hull(){translate(concat(q,[33.9]))cylinder(d=3.5,h=4.2);
   translate([q[0]*1.6,q[1]*1.6,33.9])cylinder(d=3.5,h=4.2);}
 }
}
module latch(){
 // Replaceable flexure. Press upper tab to the right; no printed load-bearing pin.
 // Bench-test flexure strain, catch engagement and creep before use with a drive.
 difference(){
  union(){
   translate([97,-2,2])cube([6,2,31]);
   // Bottom root only: leave a 2 mm rear gap along the free finger.
   translate([98,-6,7])cube([1.2,4,3]);
   translate([98,-6,7])cube([1.2,2,20]);
   translate([0,0,24])linear_extrude(2)polygon([[95.8,-12],[99.2,-12],[99.2,-5.8],[96.4,-5.8],[96.4,-10.2],[93,-10.2]]);
   translate([99,-7,20])cube([3,3,5]);
  }
  for(z=[5,30])bore_y(100,-2.1,z,2.4,2.2);
 }
}
module optical_cap(){translate([SW-12,4,38.2])cube([12,163,1]);}
module keeper(){
 // Prototype cage reaction bracket. Captive METAL 3 mm pin, not a printed pin.
 difference(){
  translate([sled_x+hx+4,-7,sled_z+39])cube([6,25,4]);
  translate([sled_x+hx+pin_dx,hy+pin_dy,sled_z+38.9])cylinder(d=3,h=4.2);
  for(y=[10,15])translate([sled_x+hx+7,y,sled_z+38.9])cylinder(d=2.4,h=4.2);
 }
}
module cassette(){
 difference(){
  union(){
   for(x=[0,pitch-8])translate([x,0,0])cube([8,cage_length,2.5]);
   for(x=[0,pitch-1.5])translate([x,0,0])cube([1.5,cage_length,cage_h]);
   for(y=[12,142])translate([0,y,0])cube([pitch,8,2.5]);
   // Front bridge moved behind the keeper and the upper-row mounting foot.
   for(y=[30,160])translate([0,y,cage_h-2.1])cube([pitch,12,2.1]);
   // Keeper mounting pedestal; pin lies ahead of the cassette mouth.
   translate([0,8,sled_z+35])cube([sled_x+hx+13,10,4]);
  }
  for(y=[30,70,110])translate([-.1,y,10])cube([pitch+.2,28,30]);
  // Continuous insertion clearance for the drive's protruding side screw heads.
  // Rear 12 mm wall ties upper and lower strips together.
  translate([-.1,-.1,9.5])cube([pitch+.2,156.1,8]);
  for(x=[4,pitch-4])for(y=[16,146])translate([x,y,-.1])cylinder(d=3.4,h=2.7);
  // Flat-head M3 screws sit flush with the sliding surface.
  for(x=[4,pitch-4])for(y=[16,146])translate([x,y,1])cylinder(d1=3.4,d2=6.4,h=1.5);
  for(y=[10,15])translate([sled_x+hx+7,y,sled_z+34.9])cylinder(d=2.4,h=4.2);
  // Half-round divider passages for the six metal spacer columns.
  for(x=[0,pitch])for(y=[16,146])translate([x,y,-.1])cylinder(d=3.4,h=cage_h+.2);
  // Upper tie-rod nuts sit below the rail top, clear of the passing carrier.
  for(x=[0,pitch])for(y=[16,146])translate([x,y,-.1])cylinder(d=5.2,h=2.6);
 }
}
module drive(){translate([(SW-101.85)/2,16,4])cube([101.85,147,26.11]);}
module assembly(a=angle,loaded=true){
 color("#7d96a8")cassette();
 color("#537488")keeper();
 color("silver")translate([sled_x+hx+pin_dx,hy+pin_dy,sled_z+33])cylinder(d=3,h=10);
 if(loaded)translate([sled_x,-travel(a),sled_z]){
  color("#d38a46")sled();
  color("#e49b4f")translate([hx,hy,0])rotate([0,0,-a])handle();
  color("#a6313c")latch();
  color([.25,.4,.45,.4])optical_cap();
  for(x=[SW-9,SW-4])color(x==SW-9?"lime":"red")bore_y(x,-.5,35.2,2,167.5);
  color("silver")translate([hx,hy,0])cylinder(d=3,h=42);
  if(show_drive)color([.4,.45,.5,.35])drive();
 }
}
module crossbar(y,upper=false,rear=false){
 z=upper?row_pitch:0;
 difference(){
  translate([0,y,z-bar_t])cube([bank_w,bar_w,bar_t]);
  if(!rear){
   for(c=[0:3])for(x=[4,pitch-4])translate([c*pitch+x,y+8,z-bar_t-.1])cylinder(d=3.4,h=bar_t+.2);
   for(c=[1:3])translate([c*pitch,y+8,z-bar_t-.1])cylinder(d=2.4,h=bar_t+.2);
  }else{
   for(x=bp_posts)for(dx=[-5,5])translate([x+dx,193,z-bar_t-.1])cylinder(d=3.4,h=bar_t+.2);
   for(x=[4,bank_w-4])translate([x,193,z-bar_t-.1])cylinder(d=3.4,h=bar_t+.2);
  }
 }
}
module base_angle(y){
 // 3/4 x 3/4 x 1/8 inch angle, horizontal flange directly under the lower bar.
 difference(){
  union(){
   translate([0,y,-2*bar_t])cube([bank_w,bar_w,bar_t]);
   translate([0,y,-bar_t-bar_w])cube([bank_w,bar_t,bar_w]);
  }
  for(c=[0:3])for(x=[4,pitch-4])translate([c*pitch+x,y+8,-2*bar_t-.1])cylinder(d=3.4,h=2*bar_t+.2);
  for(c=[1:3])translate([c*pitch,y+8,-2*bar_t-.1])cylinder(d=2.4,h=2*bar_t+.2);
  for(x=[25,bank_w-25])bore_y(x,y-.1,-14,4.5,bar_t+.2);
 }
}
module side_left(){
 difference(){
  union(){
   translate([-3,8,-6.175])cube([3,204,row_pitch+cage_h+8.175]);
   // Upper row feet; bottom front/rear bars are supported directly by metal angle.
   for(y=[8,138,184])translate([0,y,row_pitch-bar_t-3])cube([10,bar_w,3]);
   translate([0,184,-bar_t-3])cube([10,bar_w,3]);
  }
  for(z=[5,row_pitch+5])for(y=[35,90,145])translate([-3.1,y,z])cube([3.2,35,32]);
  for(y=[16,146,193])translate([4,y,row_pitch-bar_t-3.1])cylinder(d=3.4,h=3.2);
  for(y=[16,146,193])translate([4,y,row_pitch-bar_t-3.1])cylinder(d=6.8,h=2.6,$fn=6);
  translate([4,193,-bar_t-3.1])cylinder(d=3.4,h=3.2);
 }
}
module side_right(){translate([bank_w,0,0])mirror([1,0,0])side_left();}
module spacer_column(){
 difference(){cylinder(d=3,h=row_pitch-bar_t);translate([0,0,-.1])cylinder(d=2.2,h=row_pitch-bar_t+.2);}
}
module bp_support(){
 // 20 x 30 foot; two longitudinal slots. The PCB touches only 6 mm-wide edge seats.
 difference(){
  union(){
   translate([-10,0,0])cube([20,30,3]);
   translate([-10,0,3])cube([20,3,41]);
   translate([-3,-9.4,3])cube([6,12.4,3]);
   translate([-3,-9.4,6])cube([6,1.2,2]);
   translate([-3,-6.2,6])cube([6,6.2,2]);
  }
  for(x=[-5,5])hull(){translate([x,6,-.1])cylinder(d=3.4,h=3.2);translate([x,24,-.1])cylinder(d=3.4,h=3.2);}
  for(x=[-6,6])bore_y(x,-.1,40,3.4,3.2);
 }
}
module bp_clip(){
 // Bolt-on upper edge cap, vertically adjustable; pad the PCB contact surface.
 difference(){
  union(){
   translate([-3,-9.4,bp_z+bp_h+.4])cube([6,12.4,3]);
   translate([-3,-9.4,bp_z+bp_h-1.6])cube([6,1.2,2]);
   translate([-3,-6.2,bp_z+bp_h-1.6])cube([6,6.2,2]);
   translate([-10,3,bp_z+bp_h+.4])cube([20,3,8.4]);
  }
  for(x=[-6,6])hull(){bore_y(x,2.9,39,3.4,3.2);bore_y(x,2.9,42,3.4,3.2);}
 }
}
module backplane_reference(){
 // Estimated PCB envelope and connector housing centres; these are fit references.
 color([.13,.43,.32,.7])translate([bp_x,bp_y,bp_z])cube([bp_w,1.6,bp_h]);
 for(x=[64.567,172.543,280.610,388.586])color("#242a2e")translate([bp_x+x-21.8,bp_y-8,bp_z+.4])cube([43.6,8,8]);
 for(x=[96.303,204.279,312.438,420.413]){
  color("lime")translate([bp_x+x-.7,bp_y-.6,bp_z+19.334-.7])cube([1.4,.6,1.4]);
  color("red")translate([bp_x+x-.7,bp_y-.6,bp_z+13.862-.7])cube([1.4,.6,1.4]);
 }
}
module bank(loaded=true){
 for(row=[0:1]){
  for(col=[0:3])translate([col*pitch,0,row*row_pitch])assembly(0,loaded);
  for(y=[8,138])color("silver")crossbar(y,row==1);
  color("silver")crossbar(184,row==1,true);
  for(x=bp_posts)translate([x,bp_y+8,row*row_pitch]){
   color("#537488")bp_support();color("#a9bdc9")bp_clip();
  }
  if(show_backplanes)translate([0,0,row*row_pitch])backplane_reference();
 }
 for(y=[8,138])color("#8999a8")base_angle(y);
 color("#537488")side_left();color("#537488")side_right();
 for(c=[1:3])for(y=[16,146]){
  color("silver")translate([c*pitch,y,0])spacer_column();
  color("#484e54")translate([c*pitch,y,-2*bar_t-3])cylinder(d=2,h=row_pitch+2*bar_t+6);
 }
}
if(part=="assembly")assembly();
if(part=="bank")bank(show_sleds);
if(part=="empty_bay")bank(false);
if(part=="sled")sled();
if(part=="handle")handle();
if(part=="latch")latch();
if(part=="cassette")cassette();
if(part=="keeper")keeper();
if(part=="optical_cap")optical_cap();
if(part=="side_left")side_left();
if(part=="side_right")side_right();
if(part=="bp_support")bp_support();
if(part=="bp_clip")bp_clip();
