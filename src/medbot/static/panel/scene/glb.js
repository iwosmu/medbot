// Reads the solid model's file: a GLB (binary glTF 2.0), as much of it as
// scripts/scan-to-mesh.py writes. No loader from three.js's examples: this
// is 100 lines, and the file's bytes go to the graphics card as they are.
//
// What it reads: every mesh of the first scene, with its node's place;
// triangles with POSITION, and NORMAL, COLOR_0, _AO, TEXCOORD_0 when they
// are there, as floats or as whole numbers (KHR_mesh_quantization); a
// material's base colour picture when it is inside the file. What it does
// not: compressed meshes (Draco, meshopt), files with their parts outside,
// animation, skins. A file with those says so in the error.

import { BufferAttribute, BufferGeometry, InterleavedBuffer, InterleavedBufferAttribute, Matrix4, Quaternion, Vector3 } from "three";

const ARRAYS = { 5120: Int8Array, 5121: Uint8Array, 5122: Int16Array, 5123: Uint16Array, 5125: Uint32Array, 5126: Float32Array };
const SIZES = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4 };
const NAMES = { POSITION: "position", NORMAL: "normal", COLOR_0: "color", _AO: "ao", TEXCOORD_0: "uv" };
const KNOWN = ["KHR_mesh_quantization", "KHR_materials_unlit"];

// The file's bytes as { parts: [{ geometry, matrix, picture, doubleSided }] }. `picture` is a promise of an
// ImageBitmap, or null. Throws with a plain sentence.
export function readGlb(buffer) {
  const head = new DataView(buffer);
  if (buffer.byteLength < 20 || head.getUint32(0, true) !== 0x46546c67) throw new Error("not a GLB file");
  if (head.getUint32(4, true) !== 2) throw new Error("a glTF " + head.getUint32(4, true) + " file; version 2 is read");
  let doc = null, bin = null;
  for (let at = 12; at + 8 <= buffer.byteLength;) {
    const length = head.getUint32(at, true), kind = head.getUint32(at + 4, true);
    if (kind === 0x4e4f534a) doc = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, at + 8, length)));
    else if (kind === 0x004e4942 && !bin) bin = at + 8;
    at += 8 + length;
  }
  if (!doc || bin === null) throw new Error("a GLB with no data inside");
  const missing = (doc.extensionsRequired || []).filter((name) => !KNOWN.includes(name));
  if (missing.length) throw new Error("it needs " + missing.join(", ") + ", which this viewer does not read");

  // One array on the bytes for each buffer view and number type, so attributes that share a view share its upload.
  const shared = new Map();
  function attribute(index) {
    const a = doc.accessors[index], view = doc.bufferViews[a.bufferView], Type = ARRAYS[a.componentType], size = SIZES[a.type];
    if (!view || view.buffer || a.sparse || !Type || !size) throw new Error("an accessor this viewer does not read");
    const bytes = Type.BYTES_PER_ELEMENT, start = bin + (view.byteOffset || 0), offset = a.byteOffset || 0;
    const stride = view.byteStride || size * bytes;
    if (stride === size * bytes) return new BufferAttribute(new Type(buffer, start + offset, a.count * size), size, !!a.normalized);
    if (stride % bytes || offset % bytes) throw new Error("a buffer view this viewer does not read");
    const key = a.bufferView + ":" + a.componentType;
    if (!shared.has(key)) shared.set(key, new InterleavedBuffer(new Type(buffer, start, Math.floor(view.byteLength / bytes)), stride / bytes));
    return new InterleavedBufferAttribute(shared.get(key), size, offset / bytes, !!a.normalized);
  }

  const pictures = new Map();
  function picture(material) {
    const index = material?.pbrMetallicRoughness?.baseColorTexture?.index;
    if (index === undefined) return null;
    const source = doc.textures?.[index]?.source, image = doc.images?.[source], view = doc.bufferViews[image?.bufferView];
    if (!view) return null; // a picture outside the file: the part is drawn without it
    if (!pictures.has(source)) {
      const blob = new Blob([new Uint8Array(buffer, bin + (view.byteOffset || 0), view.byteLength)], { type: image.mimeType || "image/jpeg" });
      // glTF's pictures have their first row at the top; so does a bitmap, and the texture is told not to turn it.
      pictures.set(source, createImageBitmap(blob, { colorSpaceConversion: "none" }));
    }
    return pictures.get(source);
  }

  const parts = [];
  function walk(index, parent) {
    const node = doc.nodes[index], matrix = new Matrix4();
    if (node.matrix) matrix.fromArray(node.matrix);
    else matrix.compose(new Vector3(...(node.translation || [0, 0, 0])), new Quaternion(...(node.rotation || [0, 0, 0, 1])), new Vector3(...(node.scale || [1, 1, 1])));
    matrix.premultiply(parent);
    for (const p of node.mesh === undefined ? [] : doc.meshes[node.mesh].primitives) {
      if ((p.mode ?? 4) !== 4) continue; // lines and points are not surfaces
      if (p.extensions?.KHR_draco_mesh_compression) throw new Error("a Draco-compressed mesh; write it again with scripts/scan-to-mesh.py");
      const geometry = new BufferGeometry();
      for (const [name, accessor] of Object.entries(p.attributes)) if (NAMES[name]) geometry.setAttribute(NAMES[name], attribute(accessor));
      if (!geometry.getAttribute("position")) continue;
      if (p.indices !== undefined) geometry.setIndex(attribute(p.indices));
      const material = doc.materials?.[p.material];
      parts.push({ geometry, matrix, picture: picture(material), doubleSided: !!material?.doubleSided });
    }
    for (const child of node.children || []) walk(child, matrix);
  }
  for (const root of doc.scenes?.[doc.scene ?? 0]?.nodes || []) walk(root, new Matrix4());
  if (!parts.length) throw new Error("a GLB with no triangles");
  return { parts };
}
