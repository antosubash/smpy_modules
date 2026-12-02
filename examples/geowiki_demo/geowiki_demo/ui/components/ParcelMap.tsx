import type { Parcel, ParcelStatus } from '../utils/api';

interface ParcelMapProps {
  parcels: Parcel[];
  selectedId: string | null;
  highlightedId: string | null;
  proposedOverlay: { parcelId: string; polygon: number[][]; rationale: string } | null;
  onSelect: (parcelId: string) => void;
}

const STATUS_STYLE: Record<ParcelStatus, { fill: string; stroke: string }> = {
  open: { fill: 'rgba(59, 130, 246, 0.28)', stroke: '#2563eb' },
  submitted: { fill: 'rgba(245, 158, 11, 0.32)', stroke: '#d97706' },
  accepted: { fill: 'rgba(16, 185, 129, 0.34)', stroke: '#059669' },
  to_fix: { fill: 'rgba(239, 68, 68, 0.30)', stroke: '#dc2626' },
};

function pointsAttr(polygon: number[][]): string {
  return polygon.map(([x, y]) => `${x},${y}`).join(' ');
}

function centroid(polygon: number[][]): [number, number] {
  if (!polygon.length) return [50, 50];
  const sx = polygon.reduce((acc, [x]) => acc + x, 0);
  const sy = polygon.reduce((acc, [, y]) => acc + y, 0);
  return [sx / polygon.length, sy / polygon.length];
}

export function ParcelMap({
  parcels,
  selectedId,
  highlightedId,
  proposedOverlay,
  onSelect,
}: ParcelMapProps) {
  return (
    <div className="relative overflow-hidden rounded-lg border bg-slate-950 text-slate-100">
      <svg
        viewBox="0 0 100 100"
        className="h-64 w-full select-none"
        role="img"
        aria-label="GeoWiki campaign parcel map"
      >
        <defs>
          <pattern id="gw-grid" width="10" height="10" patternUnits="userSpaceOnUse">
            <path
              d="M 10 0 L 0 0 0 10"
              fill="none"
              stroke="rgba(148,163,184,0.14)"
              strokeWidth="0.3"
            />
          </pattern>
        </defs>
        <rect width="100" height="100" fill="#0f172a" />
        <rect width="100" height="100" fill="url(#gw-grid)" />

        {parcels.map((parcel) => {
          const style = STATUS_STYLE[parcel.status];
          const isSelected = parcel.id === selectedId;
          const isHighlighted = parcel.id === highlightedId;
          const [cx, cy] = centroid(parcel.polygon);
          return (
            <g
              key={parcel.id}
              data-testid={`map-parcel-${parcel.id}`}
              className="cursor-pointer"
              onClick={() => onSelect(parcel.id)}
            >
              {isHighlighted && (
                <polygon
                  points={pointsAttr(parcel.polygon)}
                  fill="none"
                  stroke="#38bdf8"
                  strokeWidth="2.4"
                  opacity="0.9"
                />
              )}
              <polygon
                points={pointsAttr(parcel.polygon)}
                fill={style.fill}
                stroke={isSelected ? '#f8fafc' : style.stroke}
                strokeWidth={isSelected ? '1.3' : '0.8'}
              />
              <text
                x={cx}
                y={cy - 1}
                textAnchor="middle"
                fill="#f8fafc"
                fontSize="3.8"
                fontWeight="700"
              >
                {parcel.id}
              </text>
              <text
                x={cx}
                y={cy + 3.4}
                textAnchor="middle"
                fill="#cbd5e1"
                fontSize="2.4"
              >
                {parcel.status}
              </text>
            </g>
          );
        })}

        {proposedOverlay && proposedOverlay.polygon.length > 0 && (
          <g data-testid="map-proposed-overlay">
            <polygon
              points={pointsAttr(proposedOverlay.polygon)}
              fill="rgba(250, 204, 21, 0.22)"
              stroke="#facc15"
              strokeWidth="1.2"
              strokeDasharray="2.2 1.4"
            />
          </g>
        )}
      </svg>

      {proposedOverlay && (
        <div
          data-testid="map-proposal-banner"
          className="border-t border-amber-500/30 bg-amber-950/70 px-3 py-1.5 text-xs text-amber-200"
        >
          <strong>Proposed delineation ({proposedOverlay.parcelId}):</strong>{' '}
          {proposedOverlay.rationale}
        </div>
      )}
    </div>
  );
}
