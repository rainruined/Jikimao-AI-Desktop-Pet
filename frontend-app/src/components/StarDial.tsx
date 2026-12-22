import { useEffect, useMemo, useState, type ReactNode } from "react";
import { dialAngle, isDaytime, starMap } from "../services/starMap";
import "./StarDial.css";

export function useNow(every = 60000) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), every);
    return () => window.clearInterval(id);
  }, [every]);
  return now;
}

const star = "M0-10Q.9-.9 10 0Q.9.9 0 10Q-.9.9-10 0Q-.9-.9 0-10Z";

// Original line art behind the local character render. No network artwork,
// desktop photographs, additional model instances or animation loops.
export function StarDial({ role, clock = true }: { role: string; clock?: boolean }) {
  const map = useMemo(() => starMap(role), [role]);
  const now = useNow();
  const angle = dialAngle(now), day = isDaytime(now);
  return <svg className="star-dial" viewBox="0 0 600 600" aria-hidden="true" data-role-stars={role} key={role}>
    <g className="dial-rings" fill="none" stroke="currentColor">
      <circle cx="300" cy="300" r="262" strokeOpacity=".5" pathLength={1}/>
      <circle cx="300" cy="300" r="238" strokeOpacity=".2"/>
      {/* 24 hour marks, with a longer one every six hours. */}
      <circle cx="300" cy="300" r="256" strokeWidth="8" strokeOpacity=".42" pathLength={240} strokeDasharray=".35 9.65" strokeDashoffset=".17"/>
      <circle cx="300" cy="300" r="250" strokeWidth="18" strokeOpacity=".55" pathLength={40} strokeDasharray=".07 9.93" strokeDashoffset=".035"/>
      <ellipse cx="300" cy="322" rx="306" ry="92" transform="rotate(-24 300 322)" strokeOpacity=".24"/>
    </g>
    <g className="dial-stars">
      {map.lines.map(([a, b], i) => <line key={i} x1={map.stars[a].x} y1={map.stars[a].y} x2={map.stars[b].x} y2={map.stars[b].y}
        stroke="currentColor" strokeOpacity=".5" strokeWidth="1"/>)}
      {map.stars.map(({ x, y, size }, i) => size === 1
        ? <circle key={i} cx={x} cy={y} r="2.6" fill="currentColor" fillOpacity=".85"/>
        : <path key={i} d={star} transform={`translate(${x} ${y}) scale(${size === 3 ? 1.55 : 1})`} fill="currentColor"/>)}
    </g>
    {clock && <g className="dial-now" transform={`rotate(${angle} 300 300)`} data-day={day || undefined}>
      <g transform={`translate(300 38) rotate(${-angle})`}>
        <circle className="dial-halo" r="19"/>
        {day ? <g><circle r="7.5" fill="currentColor"/>
          {Array.from({ length: 8 }, (_, i) => <line key={i} y1="-11" y2="-14.5" transform={`rotate(${i * 45})`} stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/>)}</g>
          : <path d="M3.4-9.4A9.8 9.8 0 1 0 9.4 4.4 7.9 7.9 0 0 1 3.4-9.4Z" fill="currentColor"/>}
      </g>
    </g>}
  </svg>;
}

// The same sky stands behind her at home, in the studio, in the setup guide
// and while the next character is on her way.
export function Sky({ role, clock, children, className = "" }: {
  role: string; clock?: boolean; children?: ReactNode; className?: string;
}) {
  return <div className={"her-sky " + className} aria-hidden="true">
    <StarDial role={role} clock={clock}/>
    {children}
  </div>;
}
