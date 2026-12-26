"use client";

import { useEffect, useRef } from "react";

/** A quiet, hand-drawn market scene that sits behind the ordering workspace. */
export function ParallaxBackdrop() {
  const sceneRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const scene = sceneRef.current;
    if (!scene) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const narrowScreen = window.matchMedia("(max-width: 700px)");
    if (reducedMotion.matches || narrowScreen.matches) return;

    let frame = 0;
    const updateDepth = (event?: Event) => {
      if (frame) return;
      frame = window.requestAnimationFrame(() => {
        frame = 0;
        const target = event?.target;
        const scrollPosition = target instanceof Element ? target.scrollTop : window.scrollY;
        const distance = Math.min(scrollPosition, 1800);
        scene.style.setProperty("--market-far", `${distance * -0.025}px`);
        scene.style.setProperty("--market-middle", `${distance * -0.055}px`);
        scene.style.setProperty("--market-near", `${distance * -0.09}px`);
      });
    };

    window.addEventListener("scroll", updateDepth, { passive: true });
    document.addEventListener("scroll", updateDepth, { capture: true, passive: true });
    updateDepth();
    return () => {
      window.removeEventListener("scroll", updateDepth);
      document.removeEventListener("scroll", updateDepth, true);
      if (frame) window.cancelAnimationFrame(frame);
    };
  }, []);

  return (
    <div ref={sceneRef} className="market-scene" aria-hidden="true">
      <div className="market-scene__layer market-scene__far">
        <svg viewBox="0 0 700 420" fill="none" xmlns="http://www.w3.org/2000/svg">
          <path d="M52 178 140 97l78 70 73-54 105 77" />
          <path d="M98 158v176h246V152M78 334h292M124 190h44v55h-44zM275 190h45v55h-45z" />
          <path d="M205 334v-91c0-31 42-31 42 0v91M97 172h254" />
          <path d="M112 174c18 18 35 18 53 0 18 18 36 18 54 0 18 18 36 18 54 0 19 18 37 18 56 0" />
          <path d="M400 334h91M421 312h54v22h-54zM433 312v-37h31v37" />
          <path d="M515 332c2-62 18-96 41-119M552 334c1-47 16-74 40-94M586 334c1-36 13-57 31-74" />
        </svg>
      </div>

      <div className="market-scene__layer market-scene__middle">
        <svg viewBox="0 0 620 430" fill="none" xmlns="http://www.w3.org/2000/svg">
          <path d="M92 290c56-92 174-124 278-58-67 112-179 148-278 58Z" />
          <path d="M108 284c88-27 157-37 245-49M151 302c45-51 81-83 128-112M191 317c36-49 62-80 94-109" />
          <ellipse cx="437" cy="258" rx="119" ry="70" transform="rotate(-12 437 258)" />
          <ellipse cx="437" cy="258" rx="91" ry="47" transform="rotate(-12 437 258)" />
          <path d="M380 233c12-13 23-13 35 0s24 13 36 0 24-13 36 0 24 13 36 0" />
          <path d="M390 214c-11-15-10-28 2-39M425 205c-8-18-5-31 9-40M459 200c-3-17 3-29 18-36" />
        </svg>
      </div>

      <div className="market-scene__layer market-scene__near">
        <svg viewBox="0 0 700 330" fill="none" xmlns="http://www.w3.org/2000/svg">
          <path d="M442 308c6-66 19-119 51-181M493 308c-2-57 7-95 31-132M535 308c6-45 20-77 44-104" />
          <path d="M480 191c-48-7-68-32-62-70 43 8 64 31 62 70ZM507 220c-38-1-59-19-62-55 38 2 59 20 62 55ZM529 179c-34-15-43-40-28-72 32 16 41 40 28 72ZM553 235c-3-36 12-58 46-66 3 36-12 58-46 66Z" />
          <path d="M90 308c77-47 152-56 226-27 32 13 60 19 86 17" />
          <path d="M91 308c48-14 83-16 119-6M123 288c15 8 26 18 36 32M183 276c-1 17 2 29 10 42M247 278c-8 14-11 26-10 39" />
        </svg>
      </div>
    </div>
  );
}
