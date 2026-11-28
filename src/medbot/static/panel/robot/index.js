// The Cerber model: a stub until the robot package (T6) is here. It has the
// four members of docs/panel/CONTRACTS.md §6 and draws nothing: the scene
// can add `object` and call the rest.

import { Object3D } from "three";

export function createRobot() {
  return {
    object: new Object3D(),   // three's frame, origin on the floor under the body's centre, looking along +x of the map
    setPose(x, y, yaw) {},    // map frame; the module converts: map (x, y, z) is three (x, z, -y)
    setMotion(v, w) {},       // m/s, rad/s: drives the gait
    update(dt) { return false; },   // true while something still moves
  };
}
