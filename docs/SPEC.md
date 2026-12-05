# TagID CloudOps 2.0.0 – Complete Enhancement & Implementation Specification

> Note (2026-12-05): the repo was already at 2.1.0 when this upgrade started, so it ships as **3.0.0**
> (decision recorded in `docs/PLAN.md`). Wherever this spec says "2.0.0", read "this upgrade".

## 1. Project Overview

Upgrade the existing TagID CloudOps application to Version 2.0.0.

This is an enhancement of the existing application. Do not rebuild the application from scratch.

First, thoroughly analyze the existing source code, database schema, backend APIs, frontend components, authentication, existing features, and application architecture.

Preserve all existing working features and improve the application by integrating the requirements below.

The goal is to build a centralized Infrastructure and DevOps Management Portal that automates routine infrastructure operations and provides complete visibility into servers, clients, deployments, SSL certificates, monitoring, and application releases.

**Application Name:** TagID CloudOps  
**Target Version:** 2.0.0

---

# 2. Complete Existing Application Analysis

Before implementation:

1. Understand the complete existing project structure.
2. Identify frontend and backend technologies.
3. Understand the existing database structure.
4. Review all existing modules and features.
5. Identify existing integrations and APIs.
6. Review authentication and role management.
7. Understand existing deployment workflows.
8. Identify reusable components.
9. Avoid duplicating existing functionality.
10. Prepare an implementation plan for Version 2.0.0.

Do not remove or break any existing working functionality.

All new modules must integrate with the existing application architecture.

---

# 3. Server Infrastructure Management

Create a complete Server Management module.

The system must allow administrators to register and manage multiple servers.

### Server information

Each server should support:

- Server name
- Hostname
- Operating system
- Operating system version
- Environment (Production, UAT, Testing, Development, Simulation)
- Server provider
- CPU cores
- RAM
- Disk capacity
- Server status
- Server description
- Server owner
- SSH username
- SSH port
- SSH authentication reference
- Server tags
- Server notes

### Multiple IP address support

Each server can have multiple IP addresses.

Support the following IP types:

| IP Type | Required |
|---|---|
| Public IP | Optional |
| Private IP | Optional |
| VPN IP / NetBird IP | Optional |
| Additional IP | Optional |

Important:

- All IP fields must be optional.
- A server may have only a public IP.
- A server may have only a private IP.
- A server may have both private and VPN IPs.
- A server may have all three IP addresses.
- Allow multiple additional IP addresses.
- Clearly identify the primary IP address.

Never force users to enter an IP address that does not exist.

---

# 4. Server Architecture Management

This is one of the most important modules.

The application must understand how infrastructure is actually deployed.

Do not assume every application follows a standard Nginx → Web → API → Worker → Database architecture.

Different clients have different infrastructure designs.

### Server role management

Each server must support one or multiple roles:

- Nginx / Reverse Proxy
- Web Server
- Frontend / UI
- Application / API Server
- Background Worker
- Database Server
- Redis / Cache Server
- Monitoring Server
- Storage Server
- Shared Infrastructure Server
- Other / Custom Role

Allow multiple roles on the same server.

### Example 1: Single-server architecture

Some clients run everything on one server.

Example:

One server contains:

- Nginx
- Frontend
- Backend API
- Workers
- PostgreSQL
- Redis

The system must represent this as one server with multiple roles.

Do not force users to create separate server records for every component.

### Example 2: Multiple-server architecture

A client may have:

- Server 1: Nginx + Frontend
- Server 2: Backend API + Workers
- Server 3: PostgreSQL
- Server 4: Redis

Represent the complete architecture and the connections between these servers.

### Example 3: Shared database architecture

One database server may be shared between multiple clients.

For example:

- Database Server: srv-p-03-db
- Client 1: V4
- Client 2: RR
- Client 3: Snitch

Each client must have its own database mapping.

Display which database belongs to which client and which application server connects to it.

### Example 4: Shared Nginx architecture

One Nginx server may host multiple client domains and route traffic to different application servers.

The architecture must clearly show:

- Nginx server
- Hosted domains
- Client mapping
- Upstream application servers
- Backend ports
- Routing relationships

### Example 5: Multiple clients on one application server

One application server may host 10–12 different clients or application instances.

The system must support this without creating unnecessary duplicate server records.

Each client must have a separate application mapping, including:

- Client name
- Application name
- Container name
- Port
- Domain
- Database connection
- Application version
- Backend version
- Frontend version
- Deployment environment

### Important architecture requirement

Server registration and client architecture mapping must be separate concepts.

One physical server can belong to multiple client architectures.

One client architecture can contain multiple servers.

One shared server can provide services to multiple clients.

Support these relationships through a flexible infrastructure data model.

---

# 5. Automatic Infrastructure Architecture Diagrams

Create an automatic architecture diagram generator.

Whenever an administrator creates or updates a client architecture, the system should generate or update its infrastructure diagram.

The diagram must visually represent:

- Nginx servers
- Web servers
- Application servers
- Worker servers
- Database servers
- Redis servers
- Monitoring servers
- Shared infrastructure
- Domains
- Application connections
- Database connections
- Client relationships

Show connections using directional arrows.

Example:

Internet → Domain → Nginx → API Server → Database

For a shared database:

```
Client A API ─┐
Client B API ─┼── Shared PostgreSQL Server
Client C API ─┘
```

### Diagram functionality

- Automatically generate diagrams from saved configuration.
- Support single-server architecture.
- Support multiple-server architecture.
- Support shared infrastructure.
- Show multiple clients on one server.
- Show multiple databases on one server.
- Display server names and IP addresses.
- Display server roles.
- Display ports and domains.
- Allow manual editing of diagram layout.
- Allow downloading diagrams as PNG, SVG or PDF.
- Allow architecture diagrams to be regenerated after configuration changes.

Provide two views:

1. Client-wise architecture.
2. Complete infrastructure architecture.

The diagram must be based on actual saved relationships, not manually hardcoded templates.

---

# 6. Client Management

Create a complete Client Management module.

Each client should have:

- Client name
- Client code
- Environment
- Application name
- Domains
- Associated servers
- Database servers
- Redis servers
- Nginx servers
- Application instances
- Frontend version
- Backend version
- Client release group
- Deployment history
- Monitoring information
- SSL information
- Notes

### Client-wise infrastructure view

When opening a client, display its complete infrastructure.

For example, opening Snitch should show:

- Application server
- Database server
- Nginx server
- Redis server
- Domains
- Container names
- Database names
- Application ports
- Current release version
- SSL expiry
- Monitoring status
- Server IP addresses

Clearly distinguish between dedicated and shared infrastructure.

### Server-to-client mapping

When opening a server, display all clients hosted on it.

Example:

Server: 10.129.0.106

Hosted clients:
- Client A
- Client B
- Client C

For each client, show:

- Application name
- Container name
- Port
- Database server
- Database name
- Domain
- Current version
- Deployment history

This is particularly important for shared application servers.

---

# 7. SSL Certificate Management

Integrate the following existing repository as the reference implementation for SSL monitoring:

Repository:
https://github.com/rupendrajangid-dev/ssl-expiry-checker.git

First, reverse-engineer and understand the repository.

Analyze:

- Project structure
- SSL certificate checking logic
- Domain checking mechanism
- Certificate expiry calculation
- Certificate issuer information
- Certificate validity
- HTTPS connection handling
- Existing APIs or scripts
- Scheduling mechanism
- Dependencies
- Error handling

Reuse suitable functionality from this repository and integrate it into the existing CloudOps application.

Do not blindly copy the repository. Adapt it to the existing backend architecture.

### SSL management functionality

Whenever a domain is added to CloudOps, automatically register it for SSL monitoring.

Display:

- Domain name
- Associated client
- Associated server
- SSL issuer
- Valid from
- Expiry date
- Remaining validity days
- Certificate status
- Last checked time
- Next check time
- HTTPS availability

### SSL status indicators

- Green: Certificate valid.
- Yellow: Certificate approaching expiry.
- Red: Certificate expired.
- Grey: Certificate check failed or status unknown.

Allow configurable expiry warning thresholds.

For example:

- 30 days
- 15 days
- 7 days
- 3 days

Run automatic scheduled checks.

Do not require users to manually add a domain separately to SSL monitoring after registering it in CloudOps.

Support manual rechecking and historical SSL check records.

---

# 8. Uptime and Domain Monitoring

Provide automatic domain and endpoint monitoring.

Whenever a domain is registered, automatically create a monitoring entry.

Monitor:

- Domain availability
- DNS resolution
- HTTP status code
- HTTPS status
- Response time
- Connection errors
- Endpoint availability
- Last successful check
- Last failed check
- Uptime percentage

Support configurable check intervals.

Provide monitoring history and downtime events.

Integrate the existing monitoring setup where possible instead of creating unnecessary duplicate monitoring infrastructure.

---

# 9. Server Monitoring

Provide a centralized server monitoring dashboard.

Display the following information wherever data sources are configured:

- CPU utilization
- RAM utilization
- Disk utilization
- Network traffic
- Server uptime
- Load average
- Running containers
- Container health
- Application availability
- Database availability

Support multiple monitoring data sources.

For example, existing Prometheus, Grafana, Node Exporter, cAdvisor and Uptime Kuma setups.

Allow administrators to configure monitoring URLs and integration details under Settings.

Do not assume every server has the same monitoring agents installed.

Clearly distinguish between actual monitoring data, unavailable data and manually entered information.

---

# 10. Graphs and Analytics Dashboard

Create a professional graphical monitoring dashboard.

Graphs should help administrators quickly understand infrastructure health.

### Server graphs

- CPU usage over time
- RAM usage over time
- Disk usage over time
- Network incoming traffic
- Network outgoing traffic
- Server uptime
- Load average

### Application graphs

- Application response time
- API availability
- Request volume
- HTTP status code distribution
- Error count
- Container resource utilization

### Domain and SSL graphs

- Domain uptime percentage
- Response time trends
- SSL expiry timeline
- SSL certificate status distribution
- Failed SSL checks

### Deployment graphs

- Deployments over time
- Successful deployments
- Failed deployments
- Deployment frequency
- Client-wise release distribution

### Dashboard filters

Provide filters for:

- Client
- Server
- Environment
- Application
- Date range
- Release group

Allow users to view 1 hour, 6 hours, 24 hours, 7 days and 30 days of historical data, depending on the available monitoring source.

Use interactive charts with tooltips and clear legends.

Avoid generating fake monitoring data. Graphs must use real connected data or clearly identified demo data.

---

# 11. Version Management System

Create a centralized release and version management system.

This is a critical module.

The system must manage versions across multiple clients, servers and release groups.

### Version information

Maintain:

- Client name
- Application name
- Release group
- Server name
- Server release version
- Backend version
- Frontend version
- Client application version
- Container image tag
- GitHub release link
- Deployment date
- Deployment status
- Developer notes

### Release groups

Allow administrators to create groups such as:

- V4
- V3
- Simulation
- RR
- Snitch
- Zudio
- Other custom groups

Each group should contain multiple servers and clients.

Example:

Release Group: V4

| Server / Client | Release |
|---|---|
| V4 Production | 4.27.0 |
| V4 Simulation | 4.27.0 |
| Demo Client | 4.27.0 |
| Testing Server | 4.27.0 |

### Version comparison

If all servers in the same release group have the same release, show green status.

If any server has a different release, show a warning.

Example:

- V4 Production: 4.27.0 – Green
- V4 Simulation: 4.27.0 – Green
- V4 Testing: 4.26.0 – Yellow

Provide a clear group-level release consistency indicator.

Do not compare versions across unrelated groups.

### Multiple component versions

Maintain separate version information for:

- Frontend
- Backend
- Workers
- Client application
- Database migration version
- Docker image version

Allow administrators to edit version information manually.

Maintain version history and audit logs.

---

# 12. Deployment Request and Approval System

Create a structured deployment request form for developers and engineering teams.

### Deployment request form

Fields:

- Client name
- Environment
- Release group
- Target server
- Application name
- Component
- Current version
- Requested version
- GitHub release URL
- Docker image tag
- Deployment notes
- Requested by
- Submission date

### Workflow

1. Developer submits deployment request.
2. Request is stored in CloudOps.
3. Manager or administrator receives notification.
4. Administrator reviews the request.
5. Administrator can approve, reject or request changes.
6. Approved requests become eligible for deployment.
7. Administrator can initiate deployment.
8. Deployment details are recorded automatically.
9. Version management is updated after successful deployment.

### Deployment functionality

When the administrator clicks Deploy:

- Fetch relevant release information from the supplied GitHub release link.
- Retrieve available version information where supported.
- Display the proposed version.
- Allow confirmation before deployment.
- Execute deployment only through an explicitly configured and authorized deployment integration.
- Capture deployment output and errors.
- Update release records after successful deployment.
- Preserve previous deployment information.

Do not automatically deploy just because a developer submits a request.

### Form editing

Allow administrators to:

- Edit submitted requests.
- Add comments.
- Change deployment details.
- Approve or reject requests.
- View complete request history.

Developers should be able to view their submitted requests and their status.

---

# 13. Deployment Group Management

Create a one-time configuration system for deployment groups.

For example:

Group: V4 Production

Associated clients:
- V4
- Simulation
- Demo
- Testing

Associated servers:
- Production API
- Production UI
- Database
- Simulation API
- Testing server

Allow administrators to create and configure groups once.

Future deployment requests should automatically use the saved group configuration.

Allow editing group membership without duplicating server or client records.

Keep deployment grouping separate from physical server grouping and client ownership.

---

# 14. Password and SSH Management

Preserve and integrate the existing password management and one-click SSH functionality.

Provide secure server connection management.

Requirements:

- SSH connection profiles
- Server-specific credentials
- SSH username
- SSH port
- Authentication method
- One-click SSH access
- Connection status
- Credential access permissions
- Credential audit history

Never expose passwords or private keys in normal server listings or audit logs.

Use encrypted credential storage and secure secret handling.

Do not execute SSH commands without appropriate authorization.

---

# 15. User, Team and Role Management

Create a flexible access control system.

Support roles such as:

### Owner
- Complete application access.
- Manage administrators.
- Manage users and permissions.
- Manage integrations and settings.
- View all audit logs.

### Administrator
- Manage servers.
- Manage clients.
- Manage architecture.
- Manage versions.
- Approve deployments.
- Manage SSL and monitoring.

### Manager
- View assigned clients and infrastructure.
- Review deployment requests.
- Approve or reject requests if authorized.
- View reports.
- Add comments.

### Developer
- Submit deployment requests.
- View assigned clients.
- View release information.
- Add comments.
- Track deployment status.

Allow custom team creation.

Allow users to be assigned to multiple teams.

Support client-level and module-level permissions.

Managers should only see information permitted by their assigned access.

---

# 16. Activity and Audit Logs

Maintain an audit trail for all important operations.

Record:

- User
- Action
- Module
- Previous value
- New value
- Timestamp
- IP address, when available
- Related server
- Related client
- Related deployment

Track:

- Server creation and editing
- Client creation and editing
- Architecture changes
- Domain registration
- SSL checks
- Version changes
- Deployment requests
- Deployment approvals
- Actual deployments
- Password access
- User and permission changes
- Integration configuration changes

Audit records must not be editable by ordinary users.

Provide search and filters.

---

# 17. Notifications and Email Integration

Create configurable email notifications.

Under Settings, allow administrators to configure:

- SMTP host
- SMTP port
- SMTP username
- SMTP password or app password
- Sender email
- Receiver email addresses
- TLS/SSL settings

Support secure storage of email credentials.

For Gmail App Password configuration, provide guidance explaining that the 16-character app password must be entered without spaces.

### Notification events

Send notifications for:

- New deployment request
- Deployment approval
- Deployment rejection
- Successful deployment
- Failed deployment
- SSL expiry warnings
- Domain downtime
- Server unavailable
- Monitoring failures
- Important infrastructure changes

Allow multiple recipients.

Allow event-wise notification settings.

Record notification delivery status.

---

# 18. Settings and Integrations

Create a centralized Settings module.

Organize settings into sections:

1. General Settings
2. User Management
3. Team Management
4. Server Settings
5. Client Settings
6. Release Groups
7. Deployment Settings
8. SSL Settings
9. Monitoring Integrations
10. Grafana Integration
11. Prometheus Integration
12. Uptime Kuma Integration
13. SSH Settings
14. Email / SMTP Settings
15. Security Settings
16. Audit Logs

Allow administrators to configure monitoring URLs and connection details.

For example, support an existing Grafana dashboard URL:

https://monitoring.tagid.co.in

Allow users to open configured monitoring dashboards directly from the relevant server or client page.

Do not hardcode environment-specific URLs.

---

# 19. UI / UX Design

Use a modern, professional enterprise dashboard design.

Application name: TagID CloudOps.

### Theme

Use a white, grey and black colour palette.

Preferred colours:

- White backgrounds
- Light grey surfaces
- Multiple shades of grey
- Dark grey text
- Black navigation elements
- Subtle borders
- Green for healthy status
- Yellow for warnings
- Red for critical errors

Avoid excessive colours, gradients and unnecessary animations.

### Main layout

Create a clean left-side navigation menu.

Suggested navigation:

1. Dashboard
2. Servers
3. Clients
4. Architecture
5. Domains & SSL
6. Monitoring
7. Deployments
8. Version Management
9. Release Groups
10. Deployment Requests
11. Password Management
12. Users & Teams
13. Activity Logs
14. Reports
15. Settings

### UI functionality

- Collapsible sidebar
- Clear page headers
- Search functionality
- Global search
- Filters
- Sorting
- Pagination
- Add / Edit forms
- Detail pages
- Modal popups
- Confirmation dialogs
- Notification panel
- Responsive design
- Consistent status indicators

Avoid cluttering pages with too much information.

Use summary cards, tables, graphs and expandable details.

---

# 20. Global Dashboard

Create a centralized infrastructure overview.

Show summary cards for:

- Total servers
- Active servers
- Unavailable servers
- Total clients
- Total domains
- Valid SSL certificates
- Expiring SSL certificates
- Expired SSL certificates
- Healthy applications
- Unhealthy applications
- Pending deployment requests
- Recent deployments

Below the summary cards, show:

- Server health graph
- CPU and RAM utilization
- Domain uptime graph
- SSL expiry overview
- Deployment activity graph
- Release group consistency
- Recent activity
- Recent deployment requests
- Infrastructure alerts

Allow filtering by environment, client and release group.

---

# 21. Data Model and Relationship Requirements

Design the database around reusable infrastructure entities.

Important entities should include:

- Users
- Roles
- Teams
- Clients
- Servers
- Server IP addresses
- Server roles
- Domains
- SSL certificates
- Monitoring configurations
- Monitoring history
- Application instances
- Infrastructure components
- Databases
- Database connections
- Architecture relationships
- Release groups
- Release records
- Component versions
- Deployment requests
- Deployment records
- Comments
- Credentials
- Notifications
- Audit logs
- Integration configurations

Important relationship rules:

- One server can have multiple IP addresses.
- One server can have multiple roles.
- One server can host multiple clients.
- One client can use multiple servers.
- One server can host multiple application instances.
- One database server can host multiple databases.
- One database can be used by multiple authorized applications.
- One Nginx server can serve multiple domains.
- One client can have multiple domains.
- One release group can contain multiple clients and servers.
- One deployment request can target multiple authorized deployment components.

Use proper foreign keys, indexes and validation.

Avoid duplicating server records when mapping shared infrastructure.

---

# 22. Security and Reliability

Implement:

- Role-based access control
- Secure authentication
- Password hashing
- Encrypted credentials
- Secure SSH key handling
- Input validation
- API authorization
- Audit logging
- Rate limiting
- Secure session handling
- Backup and recovery procedures
- Error handling
- Background job management

Never expose secrets in frontend responses or application logs.

All destructive operations must require confirmation.

All deployment operations must require explicit authorization.

---

# 23. Version 2.0.0 Implementation Strategy

Implement this as an incremental upgrade.

### Phase 1: Existing Application Analysis
- Review existing source code.
- Identify existing features.
- Review the database and APIs.
- Prepare the technical architecture.

### Phase 2: Infrastructure Foundation
- Server management.
- Multiple IP support.
- Server roles.
- Client management.
- Shared infrastructure mapping.

### Phase 3: Architecture Visualization
- Automatic architecture generation.
- Server-to-client mapping.
- Shared DB and Nginx diagrams.
- Client-wise infrastructure views.

### Phase 4: SSL and Monitoring
- Integrate ssl-expiry-checker.
- Automatic domain registration.
- SSL expiry monitoring.
- Domain uptime monitoring.
- Server monitoring integrations.

### Phase 5: Version and Deployment Management
- Release groups.
- Version comparison.
- Deployment request forms.
- Approval workflow.
- Deployment integration.
- Version history.

### Phase 6: Access and Automation
- User and team management.
- Audit logs.
- Email notifications.
- SSH integration.
- Centralized settings.

### Phase 7: Dashboard and Analytics
- Graphs.
- Infrastructure health.
- Client-wise reports.
- Deployment analytics.
- SSL and uptime analytics.

### Phase 8: Testing and Release
- Regression testing.
- API testing.
- Database migration testing.
- Security testing.
- Permission testing.
- Deployment workflow testing.
- Performance testing.

---

# 24. Critical Development Instructions

1. Do not rebuild the existing application.
2. Do not remove existing working features.
3. Do not create duplicate server or client records.
4. Support shared infrastructure as a first-class concept.
5. Support single-server and multi-server architecture.
6. Support multiple clients on one server, including 10–12 or more clients.
7. Make all IP addresses optional.
8. Automatically register newly added domains for SSL and uptime monitoring.
9. Use the supplied SSL repository as a reference implementation after thoroughly reviewing it.
10. Generate architecture diagrams from actual infrastructure relationships.
11. Maintain release groups and compare versions only within the same group.
12. Automatically update version records only after confirmed successful deployments.
13. Keep deployment forms editable.
14. Maintain complete audit history.
15. Integrate existing Grafana, Prometheus, Uptime Kuma and other monitoring infrastructure.
16. Do not create fake server, SSL, deployment or monitoring information.
17. Build reusable components and maintain clean backend APIs.
18. Make database migrations safe and reversible.
19. Preserve existing application data.
20. Do not perform production deployment or destructive infrastructure changes without explicit approval.

## Final Objective

TagID CloudOps 2.0.0 should become a centralized infrastructure management platform where an administrator can:

- Register a server once.
- Assign multiple IP addresses and roles.
- Map multiple clients to that server.
- Map shared databases and Nginx infrastructure.
- Understand which application uses which server and database.
- Automatically generate infrastructure diagrams.
- Monitor domains and SSL certificates.
- Track server health and uptime.
- View monitoring graphs.
- Manage client-wise application versions.
- Maintain release groups.
- Receive developer deployment requests.
- Review and approve deployments.
- Track deployment history.
- Manage SSH access and credentials.
- View all infrastructure activities.
- Receive automatic email notifications.

The overall experience should be simple, professional and highly automated.

The application should reduce manual infrastructure tracking and eliminate the need to maintain separate spreadsheets for servers, client architecture, SSL certificates, releases and deployments.
