import { ArchitectureEditor } from "../components/Architecture";
import { PageHead } from "../components/Layout";

/** Complete infrastructure diagram: every client, shared server, database, domain and route. */
export function ArchitecturePage() {
  return (
    <>
      <PageHead title="Architecture" sub="Complete infrastructure, generated from saved servers, clients, applications, databases and Nginx routes" />
      <ArchitectureEditor clientName="TagID infrastructure" />
    </>
  );
}
