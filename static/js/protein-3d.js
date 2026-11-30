/**
 * MediLens AI — Interactive 3D Biological Macromolecular Structure
 * Procedural Alpha-Helix Ribbons, Ligand Clusters & Catalytic Sites
 * Client-Side Three.js WebGL (100% Railway Safe & Lightweight)
 */

(function () {
  'use strict';

  function initProteinViewer() {
    const container = document.getElementById('protein3dContainer');
    const canvas = document.getElementById('proteinCanvas');
    const fallbackImg = document.getElementById('proteinFallbackImg');
    const badge = document.getElementById('protein3dBadge');
    const resetBtn = document.getElementById('resetProteinBtn');

    if (!container || !canvas) return;

    // Verify Three.js availability
    if (typeof THREE === 'undefined') {
      console.warn('Three.js not loaded. Keeping high-res fallback visual.');
      return;
    }

    // Verify WebGL availability
    function isWebGLAvailable() {
      try {
        const c = document.createElement('canvas');
        return !!(window.WebGLRenderingContext && (c.getContext('webgl') || c.getContext('experimental-webgl')));
      } catch (e) {
        return false;
      }
    }

    if (!isWebGLAvailable()) {
      console.info('WebGL unavailable. Displaying static pharmacological structure.');
      return;
    }

    // --- Scene, Camera, Renderer ---
    const scene = new THREE.Scene();

    const width = container.clientWidth || 540;
    const height = container.clientHeight || 540;

    const camera = new THREE.PerspectiveCamera(40, width / height, 0.1, 1000);
    camera.position.set(0, 0, 26);

    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({
        canvas: canvas,
        alpha: true,
        antialias: true,
        powerPreference: 'high-performance',
      });
    } catch (err) {
      console.warn('WebGLRenderer initialization failed:', err);
      return;
    }

    renderer.setSize(width, height);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x000000, 0);

    // --- Master Protein Group ---
    const proteinGroup = new THREE.Group();
    scene.add(proteinGroup);

    // --- Materials Palette (Directly Matching Biological Reference) ---
    // Warm peach/apricot/coral satin ribbons
    const peachRibbonMaterial = new THREE.MeshStandardMaterial({
      color: 0xF59B72,
      roughness: 0.38,
      metalness: 0.08,
      side: THREE.DoubleSide,
    });

    const coralRibbonMaterial = new THREE.MeshStandardMaterial({
      color: 0xE27D60,
      roughness: 0.42,
      metalness: 0.06,
      side: THREE.DoubleSide,
    });

    const apricotRibbonMaterial = new THREE.MeshStandardMaterial({
      color: 0xF9B48F,
      roughness: 0.35,
      metalness: 0.1,
      side: THREE.DoubleSide,
    });

    // Connector loops (slender peptide chain)
    const loopMaterial = new THREE.MeshStandardMaterial({
      color: 0xF09E7B,
      roughness: 0.45,
      metalness: 0.05,
    });

    // Deep royal purple/violet glossy ligand atoms
    const purpleAtomMaterial = new THREE.MeshStandardMaterial({
      color: 0x48236B,
      roughness: 0.22,
      metalness: 0.28,
    });

    const purpleAtomLightMaterial = new THREE.MeshStandardMaterial({
      color: 0x663399,
      roughness: 0.25,
      metalness: 0.2,
    });

    // Covalent bonds
    const bondMaterial = new THREE.MeshStandardMaterial({
      color: 0x502875,
      roughness: 0.4,
      metalness: 0.15,
    });

    // Radiant emerald catalytic active sites
    const emeraldActiveMaterial = new THREE.MeshStandardMaterial({
      color: 0x10B981,
      emissive: 0x059669,
      emissiveIntensity: 0.5,
      roughness: 0.28,
      metalness: 0.2,
    });

    const mintActiveMaterial = new THREE.MeshStandardMaterial({
      color: 0x34D399,
      emissive: 0x10B981,
      emissiveIntensity: 0.35,
      roughness: 0.3,
      metalness: 0.15,
    });

    // --- Procedural Alpha-Helix Generator ---
    /**
     * Generates a realistic coiled alpha-helix curve in 3D space
     */
    function createHelixPoints(config) {
      const {
        start = new THREE.Vector3(0, 0, 0),
        axis = new THREE.Vector3(0, 1, 0).normalize(),
        length = 8,
        radius = 1.35,
        pitch = 1.6,
        turns = 3.5,
        wobble = 0.15,
      } = config;

      // Create an orthonormal coordinate system around axis
      const tangent = axis.clone().normalize();
      let normal = new THREE.Vector3(1, 0, 0);
      if (Math.abs(tangent.dot(normal)) > 0.9) {
        normal = new THREE.Vector3(0, 1, 0);
      }
      const binormal = new THREE.Vector3().crossVectors(tangent, normal).normalize();
      normal.crossVectors(binormal, tangent).normalize();

      const points = [];
      const totalSteps = Math.floor(turns * 28);

      for (let i = 0; i <= totalSteps; i++) {
        const progress = i / totalSteps;
        const angle = progress * turns * Math.PI * 2;
        const currentLength = (progress - 0.5) * length;

        // Helix coordinates
        const r = radius * (1 + Math.sin(progress * Math.PI) * 0.12);
        const cosA = Math.cos(angle);
        const sinA = Math.sin(angle);

        // Calculate 3D position
        const pt = new THREE.Vector3()
          .copy(start)
          .addScaledVector(tangent, currentLength)
          .addScaledVector(normal, cosA * r)
          .addScaledVector(binormal, sinA * r);

        // Organic biological micro-wobble
        pt.x += Math.sin(progress * 7.0) * wobble;
        pt.y += Math.cos(progress * 5.0) * wobble;
        pt.z += Math.sin(progress * 6.0) * wobble;

        points.push(pt);
      }

      return points;
    }

    // --- Build Primary Alpha-Helical Domains ---
    const helixConfigs = [
      // 1. Prominent Right Front Helix (The signature helix from reference)
      {
        start: new THREE.Vector3(2.6, 0.4, 1.8),
        axis: new THREE.Vector3(0.35, 1.0, -0.2).normalize(),
        length: 8.8,
        radius: 1.5,
        turns: 3.8,
        material: peachRibbonMaterial,
        tubeRadius: 0.44,
      },
      // 2. Top-Left Twisting Arch Helix
      {
        start: new THREE.Vector3(-1.8, 3.8, -0.6),
        axis: new THREE.Vector3(0.9, -0.25, 0.35).normalize(),
        length: 7.2,
        radius: 1.35,
        turns: 3.2,
        material: apricotRibbonMaterial,
        tubeRadius: 0.42,
      },
      // 3. Left Lateral Helix (Descending)
      {
        start: new THREE.Vector3(-4.2, -0.8, 0.5),
        axis: new THREE.Vector3(0.2, 0.95, 0.25).normalize(),
        length: 8.0,
        radius: 1.4,
        turns: 3.4,
        material: coralRibbonMaterial,
        tubeRadius: 0.45,
      },
      // 4. Bottom Horizontal Base Helix
      {
        start: new THREE.Vector3(0.4, -4.0, 0.2),
        axis: new THREE.Vector3(0.92, -0.15, 0.35).normalize(),
        length: 7.6,
        radius: 1.3,
        turns: 3.2,
        material: peachRibbonMaterial,
        tubeRadius: 0.43,
      },
      // 5. Back Deep Stabilizing Helix
      {
        start: new THREE.Vector3(-0.6, 0.8, -3.2),
        axis: new THREE.Vector3(-0.4, 0.85, 0.35).normalize(),
        length: 6.8,
        radius: 1.25,
        turns: 2.8,
        material: coralRibbonMaterial,
        tubeRadius: 0.40,
      },
      // 6. Center Upper Folded Helix
      {
        start: new THREE.Vector3(0.2, 2.0, -0.4),
        axis: new THREE.Vector3(-0.3, 0.5, 0.8).normalize(),
        length: 5.5,
        radius: 1.2,
        turns: 2.4,
        material: apricotRibbonMaterial,
        tubeRadius: 0.41,
      },
    ];

    const helixEndpoints = [];

    helixConfigs.forEach((cfg) => {
      const pts = createHelixPoints(cfg);
      const curve = new THREE.CatmullRomCurve3(pts);
      const geometry = new THREE.TubeGeometry(curve, 100, cfg.tubeRadius, 14, false);
      const mesh = new THREE.Mesh(geometry, cfg.material);
      proteinGroup.add(mesh);

      // Save start and end points for connecting loops
      helixEndpoints.push({
        start: pts[0],
        end: pts[pts.length - 1],
      });
    });

    // --- Build Inter-Helical Peptide Connector Loops ---
    const loopConnections = [
      { from: helixEndpoints[0].end, to: helixEndpoints[1].start, mid: new THREE.Vector3(1.2, 4.6, 1.0) },
      { from: helixEndpoints[1].end, to: helixEndpoints[2].start, mid: new THREE.Vector3(-3.8, 2.2, 0.0) },
      { from: helixEndpoints[2].end, to: helixEndpoints[3].start, mid: new THREE.Vector3(-2.8, -3.8, 1.2) },
      { from: helixEndpoints[3].end, to: helixEndpoints[4].start, mid: new THREE.Vector3(2.5, -2.5, -2.0) },
      { from: helixEndpoints[4].end, to: helixEndpoints[5].start, mid: new THREE.Vector3(-1.0, 1.6, -2.2) },
      { from: helixEndpoints[5].end, to: helixEndpoints[0].start, mid: new THREE.Vector3(1.8, 1.2, 1.0) },
    ];

    loopConnections.forEach((conn) => {
      const loopCurve = new THREE.CatmullRomCurve3([
        conn.from,
        conn.mid,
        conn.to,
      ]);
      const loopGeom = new THREE.TubeGeometry(loopCurve, 32, 0.22, 10, false);
      const loopMesh = new THREE.Mesh(loopGeom, loopMaterial);
      proteinGroup.add(loopMesh);
    });

    // --- Build Purple Ligand Cluster & Covalent Bonds (Central Crevice) ---
    const atomSphereGeom = new THREE.SphereGeometry(1, 16, 16);
    const atomGroup = new THREE.Group();
    proteinGroup.add(atomGroup);

    // Atom coordinates inspired by heme / active molecular pocket in reference
    const ligandPositions = [
      // Primary purple cluster
      { x: -0.4, y: 0.2, z: 0.6, r: 0.52, mat: purpleAtomMaterial },
      { x: 0.2, y: 0.8, z: 0.8, r: 0.44, mat: purpleAtomMaterial },
      { x: -1.0, y: 0.6, z: 0.9, r: 0.40, mat: purpleAtomLightMaterial },
      { x: -0.2, y: -0.6, z: 0.5, r: 0.48, mat: purpleAtomMaterial },
      { x: 0.6, y: -0.2, z: 1.0, r: 0.42, mat: purpleAtomLightMaterial },
      { x: -1.4, y: -0.2, z: 0.7, r: 0.46, mat: purpleAtomMaterial },
      { x: 0.8, y: 0.9, z: 0.4, r: 0.38, mat: purpleAtomMaterial },
      { x: -0.8, y: -1.2, z: 0.4, r: 0.44, mat: purpleAtomLightMaterial },
      { x: 0.1, y: -1.1, z: 0.8, r: 0.40, mat: purpleAtomMaterial },
      { x: -1.8, y: 1.2, z: 0.3, r: 0.36, mat: purpleAtomMaterial },
      { x: 1.2, y: -0.8, z: 0.7, r: 0.35, mat: purpleAtomMaterial },
      { x: -0.5, y: 1.4, z: 0.2, r: 0.42, mat: purpleAtomLightMaterial },

      // Secondary cluster (upper cleft)
      { x: 0.4, y: 2.4, z: -0.2, r: 0.45, mat: purpleAtomMaterial },
      { x: -0.3, y: 2.7, z: -0.1, r: 0.40, mat: purpleAtomLightMaterial },
      { x: 0.9, y: 2.9, z: -0.5, r: 0.38, mat: purpleAtomMaterial },

      // Secondary cluster (lower right cleft)
      { x: 1.6, y: -1.8, z: 0.2, r: 0.46, mat: purpleAtomMaterial },
      { x: 1.2, y: -2.4, z: 0.5, r: 0.40, mat: purpleAtomLightMaterial },
      { x: 2.0, y: -2.6, z: -0.1, r: 0.38, mat: purpleAtomMaterial },

      // Catalytic Luminescent Green Active Atoms (from reference)
      { x: -0.1, y: 0.1, z: -0.2, r: 0.38, mat: emeraldActiveMaterial },
      { x: 0.5, y: 0.3, z: 0.1, r: 0.34, mat: mintActiveMaterial },
      { x: -0.7, y: -0.4, z: -0.1, r: 0.36, mat: emeraldActiveMaterial },
      { x: 0.2, y: -0.3, z: -0.4, r: 0.32, mat: mintActiveMaterial },
      { x: -0.6, y: 0.9, z: -0.3, r: 0.30, mat: emeraldActiveMaterial },
      { x: 1.0, y: 1.8, z: 0.2, r: 0.28, mat: mintActiveMaterial },
      { x: 1.4, y: -1.2, z: 0.9, r: 0.30, mat: emeraldActiveMaterial },
    ];

    const atomMeshes = [];
    ligandPositions.forEach((pos) => {
      const atom = new THREE.Mesh(atomSphereGeom, pos.mat);
      atom.position.set(pos.x, pos.y, pos.z);
      atom.scale.setScalar(pos.r);
      atomGroup.add(atom);
      atomMeshes.push(atom);
    });

    // Create covalent bonds between adjacent atoms within distance
    const bondCylGeom = new THREE.CylinderGeometry(0.08, 0.08, 1, 8);
    for (let i = 0; i < ligandPositions.length; i++) {
      for (let j = i + 1; j < ligandPositions.length; j++) {
        const p1 = new THREE.Vector3(ligandPositions[i].x, ligandPositions[i].y, ligandPositions[i].z);
        const p2 = new THREE.Vector3(ligandPositions[j].x, ligandPositions[j].y, ligandPositions[j].z);
        const dist = p1.distanceTo(p2);

        // Typical molecular bond threshold
        if (dist > 0.4 && dist < 1.35) {
          const bond = new THREE.Mesh(bondCylGeom, bondMaterial);
          const mid = new THREE.Vector3().addVectors(p1, p2).multiplyScalar(0.5);
          bond.position.copy(mid);
          bond.scale.set(1, dist, 1);
          bond.quaternion.setFromUnitVectors(
            new THREE.Vector3(0, 1, 0),
            p2.clone().sub(p1).normalize()
          );
          atomGroup.add(bond);
        }
      }
    }

    // --- Studio Lighting Setup ---
    // Warm ambient light matching #F4F4F0 background
    const ambientLight = new THREE.AmbientLight(0xFFF7F0, 1.15);
    scene.add(ambientLight);

    // Primary Key Light (Top-Left Warm Studio Fill)
    const keyLight = new THREE.DirectionalLight(0xFFF2E6, 1.4);
    keyLight.position.set(16, 22, 18);
    scene.add(keyLight);

    // Soft Blue-Violet Fill Light (Bottom-Right)
    const fillLight = new THREE.DirectionalLight(0xE0E7FF, 0.7);
    fillLight.position.set(-14, -12, 12);
    scene.add(fillLight);

    // Rim Light (Accentuates peach ribbon edges)
    const rimLight = new THREE.DirectionalLight(0xFFE8DE, 0.85);
    rimLight.position.set(0, -18, -14);
    scene.add(rimLight);

    // Catalytic Emerald Core Glow Light
    const coreLight = new THREE.PointLight(0x10B981, 0.9, 8);
    coreLight.position.set(0, 0, 0);
    proteinGroup.add(coreLight);

    // Default Starting Orientation (Matches reference angle)
    const defaultRotationX = 0.15;
    const defaultRotationY = -0.35;
    proteinGroup.rotation.x = defaultRotationX;
    proteinGroup.rotation.y = defaultRotationY;

    // --- Smooth Interactive Rotation & Damping Physics ---
    let isDragging = false;
    let previousPointer = { x: 0, y: 0 };
    let targetRotationX = defaultRotationX;
    let targetRotationY = defaultRotationY;
    let velocityX = 0;
    let velocityY = 0;
    let idleCounter = 0;

    function onPointerDown(e) {
      isDragging = true;
      idleCounter = 0;
      previousPointer.x = e.clientX || (e.touches && e.touches[0].clientX) || 0;
      previousPointer.y = e.clientY || (e.touches && e.touches[0].clientY) || 0;
      container.style.cursor = 'grabbing';
    }

    function onPointerMove(e) {
      if (!isDragging) return;
      idleCounter = 0;

      const currentX = e.clientX || (e.touches && e.touches[0].clientX) || 0;
      const currentY = e.clientY || (e.touches && e.touches[0].clientY) || 0;

      const deltaX = currentX - previousPointer.x;
      const deltaY = currentY - previousPointer.y;

      // Sensitivity factor
      const sensitivity = 0.0055;
      targetRotationY += deltaX * sensitivity;
      targetRotationX += deltaY * sensitivity;

      // Cap vertical pitch to prevent gimbal disorientation
      targetRotationX = Math.max(-1.4, Math.min(1.4, targetRotationX));

      velocityX = deltaY * sensitivity;
      velocityY = deltaX * sensitivity;

      previousPointer.x = currentX;
      previousPointer.y = currentY;
    }

    function onPointerUp() {
      isDragging = false;
      container.style.cursor = 'grab';
    }

    // Attach pointer events for seamless mouse and touch support
    container.addEventListener('pointerdown', onPointerDown, { passive: true });
    window.addEventListener('pointermove', onPointerMove, { passive: true });
    window.addEventListener('pointerup', onPointerUp, { passive: true });
    window.addEventListener('pointercancel', onPointerUp, { passive: true });

    // Touch event fallbacks for older mobile browsers
    container.addEventListener('touchstart', onPointerDown, { passive: true });
    window.addEventListener('touchmove', onPointerMove, { passive: true });
    window.addEventListener('touchend', onPointerUp, { passive: true });

    // Reset button listener
    if (resetBtn) {
      resetBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        targetRotationX = defaultRotationX;
        targetRotationY = defaultRotationY;
        velocityX = 0;
        velocityY = 0;
        idleCounter = 0;
      });
    }

    // --- Dynamic Resizing ---
    function handleResize() {
      const newWidth = container.clientWidth;
      const newHeight = container.clientHeight;
      if (!newWidth || !newHeight) return;

      camera.aspect = newWidth / newHeight;
      camera.updateProjectionMatrix();

      renderer.setSize(newWidth, newHeight);
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    }

    const resizeObserver = new ResizeObserver(() => {
      handleResize();
    });
    resizeObserver.observe(container);
    window.addEventListener('resize', handleResize);

    // --- Animation Loop ---
    let lastTime = performance.now();
    let hasRenderedFirstFrame = false;

    function animate(currentTime) {
      requestAnimationFrame(animate);

      const delta = Math.min((currentTime - lastTime) / 1000, 0.1);
      lastTime = currentTime;

      if (!isDragging) {
        idleCounter += delta;

        // Apply inertia decay
        targetRotationX += velocityX;
        targetRotationY += velocityY;
        velocityX *= 0.92;
        velocityY *= 0.92;

        // Resume gentle floating auto-rotation when idle
        if (idleCounter > 1.0) {
          targetRotationY += 0.0035;
          // Organic floating bobbing motion
          proteinGroup.position.y = Math.sin(currentTime * 0.0012) * 0.28;
          proteinGroup.position.x = Math.cos(currentTime * 0.0008) * 0.15;
        }
      }

      // Smooth lerp damping to target rotation
      proteinGroup.rotation.x += (targetRotationX - proteinGroup.rotation.x) * 0.085;
      proteinGroup.rotation.y += (targetRotationY - proteinGroup.rotation.y) * 0.085;

      renderer.render(scene, camera);

      // Smooth reveal on first successful frame
      if (!hasRenderedFirstFrame) {
        hasRenderedFirstFrame = true;
        canvas.classList.add('loaded');
        if (fallbackImg) fallbackImg.classList.add('hidden-behind-canvas');
        if (badge) badge.classList.add('visible');
      }
    }

    requestAnimationFrame(animate);
  }

  // Initialize once DOM is ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initProteinViewer);
  } else {
    initProteinViewer();
  }
})();
