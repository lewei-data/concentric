export function GeoHubPage() {
  return (
    <section style={{ height: "calc(100vh - 150px)", minHeight: 620 }}>
      <iframe
        src="/geohub/"
        title="MetaHubGeo · 同心元 GEO / A2A 可见性中枢"
        style={{
          width: "100%",
          height: "100%",
          border: 0,
          borderRadius: 16,
          background: "#0b0c0e",
          display: "block",
        }}
      />
    </section>
  );
}
