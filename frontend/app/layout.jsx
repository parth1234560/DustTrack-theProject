import "./styles.css";

export const metadata = {
  title: "DustTrack",
  description: "Municipal road dust inspection MVP"
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
