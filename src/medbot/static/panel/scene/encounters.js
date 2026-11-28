// Exercise figures share the building, lighting and metre scale of the real renderer.
import {
  BoxGeometry, CylinderGeometry, Group, Mesh, MeshStandardMaterial, PerspectiveCamera,
  SphereGeometry, SRGBColorSpace, Vector3, WebGLRenderTarget,
} from "three";
import { CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";

const WIDTH = 640, HEIGHT = 360;

export function createExerciseFigures() {
  const object = new Group(), figures = new Map(), materials = new Map();
  const sphere = new SphereGeometry(1, 16, 12);
  const cylinder = new CylinderGeometry(1, 1, 1, 12);
  const box = new BoxGeometry(1, 1, 1);
  const up = new Vector3(0, 1, 0);

  function part(parent, geometry, colour, position, scale) {
    if (!materials.has(colour)) materials.set(colour, new MeshStandardMaterial({ color: colour, roughness: 0.9 }));
    const mesh = new Mesh(geometry, materials.get(colour));
    mesh.position.set(...position);
    mesh.scale.set(...scale);
    parent.add(mesh);
    return mesh;
  }

  function limb(parent, a, b, radius, colour) {
    const direction = new Vector3(...b).sub(new Vector3(...a));
    const centre = a.map((coord, i) => (coord + b[i]) / 2);
    const bone = part(parent, cylinder, colour, centre, [radius, direction.length(), radius]);
    bone.quaternion.setFromUnitVectors(up, direction.normalize());
    part(parent, sphere, colour, b, [radius, radius, radius]);
  }

  function build(person) {
    const figure = new Group();
    const variant = Number(person.id.split("-").pop()) - 1;
    const skin = ["#af795a", "#d2a27d", "#805844"][variant] || "#bb8a68";
    const hair = ["#3e302c", "#6a4433", "#282426"][variant] || "#403430";
    const shirt = person.color, trousers = "#373f50", shoes = "#273340";
    const shape = (colour, at, size) => part(figure, sphere, colour, at, size);
    // The body axis is +X toward the head. Height is Three.js Y.
    shape(trousers, [-0.05, .14, 0], [.20, .12, .17]);
    shape(shirt, [.20, .17, 0], [.30, .15, .215]);
    shape(shirt, [.41, .17, 0], [.12, .12, .235]);
    shape(skin, [.54, .16, 0], [.12, .08, .087]);
    shape(hair, [.73, .155, 0], [.172, .136, .13]);
    shape(skin, [.69, .211, 0], [.145, .115, .116]);
    shape(skin, [.68, .318, 0], [.037, .031, .031]); // nose, toward the ceiling
    for (const side of [-1, 1]) {
      shape(hair, [.728, .303, side * .047], [.012, .007, .011]);
      shape(skin, [.692, .192, side * .12], [.036, .045, .022]);
      const shoulder = [.42, .17, side * .175];
      const across = side === -1 && variant !== 1;
      const elbow = [.16, .10, side * (across ? .35 : .29)];
      const hand = across ? [.29, .29, -.11] : [-.08, .075, side * .32];
      limb(figure, shoulder, elbow, .071, shirt);
      limb(figure, elbow, hand, .054, skin);
      shape(skin, hand, [.08, .045, .056]);
      const hip = [-.095, .13, side * .095];
      const knee = [-.405, side === 1 && variant === 1 ? .225 : .11, side * .12];
      const ankle = [-.73, .079, side * .14];
      limb(figure, hip, knee, .098, trousers);
      limb(figure, knee, ankle, .076, trousers);
      shape(shoes, [-.796, .079, side * .14], [.115, .079, .081]);
    }
    // A fabric zip and the contrasting band identify a drill jacket from the camera.
    part(figure, box, "#e9e4c9", [.25, .314, 0], [.31, .012, .017]);
    const tag = document.createElement("span");
    tag.className = "exercise-figure-name";
    tag.textContent = person.name;
    tag.style.cssText = "padding:1px 5px;border-radius:3px;background:#17242de6;color:white;font:600 10px/1.4 system-ui;pointer-events:none";
    const label = new CSS2DObject(tag);
    label.position.set(.10, .51, 0);
    figure.add(label);
    return { object: figure, label, person };
  }

  function remove(id, f) {
    f.label.removeFromParent();
    f.object.removeFromParent();
    figures.delete(id);
  }

  function set(people = []) {
    const ids = new Set(people.map(p => p.id));
    for (const [id, f] of figures) if (!ids.has(id)) remove(id, f);
    for (const p of people) {
      let f = figures.get(p.id);
      if (!f) {
        f = build(p);
        figures.set(p.id, f);
        object.add(f.object);
      }
      f.person = p;
      f.object.position.set(p.x, .026, -p.y);
      f.object.rotation.y = p.yaw;
    }
  }

  function at(point) {
    for (const f of figures.values()) {
      const p = f.person, dx = point.x - p.x, dy = point.y - p.y;
      const cos = Math.cos(p.yaw), sin = Math.sin(p.yaw);
      if (Math.abs(dx * cos + dy * sin) < .97 && Math.abs(dy * cos - dx * sin) < .44) return p;
    }
    return null;
  }

  return {
    object, set, at, get: id => figures.get(id)?.person,
    dispose() {
      set([]);
      for (const material of materials.values()) material.dispose();
      for (const geometry of [box, cylinder, sphere]) geometry.dispose();
    },
  };
}

// The virtual head-mounted camera turns toward the participant. Render to its own target
// so a recording keeps its fixed field of view as the operator orbits or resizes the map.
export function createExerciseCamera(renderer, scene) {
  const camera = new PerspectiveCamera(69, WIDTH / HEIGHT, .04, 100);
  let target, pixels, image;

  function render(person, pose, canvas, overlays) {
    if (!pose || !person || Math.hypot(pose.x - person.x, pose.y - person.y) > 2.21 || !canvas) return false;
    const ctx = canvas.getContext("2d");
    if (!ctx) return false;
    if (!target) {
      target = new WebGLRenderTarget(WIDTH, HEIGHT);
      target.texture.colorSpace = SRGBColorSpace;
      pixels = new Uint8Array(WIDTH * HEIGHT * 4);
      image = ctx.createImageData(WIDTH, HEIGHT);
    }
    if (canvas.width !== WIDTH) canvas.width = WIDTH;
    if (canvas.height !== HEIGHT) canvas.height = HEIGHT;
    camera.position.set(pose.x, .68, -pose.y);
    camera.lookAt(person.x, .14, -person.y);
    const previous = renderer.getRenderTarget();
    const shown = overlays.filter(o => o?.visible);
    try {
      for (const o of shown) o.visible = false;
      renderer.setRenderTarget(target);
      renderer.render(scene, camera);
      renderer.readRenderTargetPixels(target, 0, 0, WIDTH, HEIGHT, pixels);
    } finally {
      renderer.setRenderTarget(previous);
      for (const o of shown) o.visible = true;
    }
    // WebGL reads from the bottom; ImageData rows start at the top.
    const stride = WIDTH * 4;
    for (let y = 0; y < HEIGHT; y++) {
      const start = (HEIGHT - 1 - y) * stride;
      image.data.set(pixels.subarray(start, start + stride), y * stride);
    }
    ctx.putImageData(image, 0, 0);
    return true;
  }
  return { render, dispose: () => target?.dispose() };
}
