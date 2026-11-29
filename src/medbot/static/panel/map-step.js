// Convert a step in the robot's frame to map coordinates, in metres.
export function stepGoal(pose, forward, left) {
  const cos = Math.cos(pose.yaw), sin = Math.sin(pose.yaw);
  return { x: pose.x + cos * forward - sin * left, y: pose.y + sin * forward + cos * left };
}
