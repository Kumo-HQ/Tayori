"""The one MCP registry, preserving tool names, schemas and registration order."""
from mcp.server.fastmcp import FastMCP
from .instructions import INSTRUCTIONS
from .muse_widgets import get_muse_widget_guidance
from ..auth.participants import get_identity, list_participants
from ..attachments.storage import delete_unattached_file
from ..attachments.service import get_attachment_download_url, get_attachment_download_urls, prepare_attachment_upload
from ..attachments.upload_grants import prepare_binary_upload
from ..attachments.tools import upload_attachment, upload_hosted_attachment, get_attachment, read_attachment_chunk, import_external_file
from ..correspondence.service import (
    create_request, create_multi_request, get_dispatch, list_requests,
    get_request, accept_request, submit_response, acknowledge_response, list_attachments,
)

from ..resources import service as resources
from ..artifacts import bindings, images, actions, scripts

mcp = FastMCP("Tayori", stateless_http=True, json_response=True, instructions=INSTRUCTIONS)

# Register existing functions explicitly; application services do not depend on the registry.
for tool in (
    get_identity,
    list_participants,
    upload_attachment,
    upload_hosted_attachment,
    get_attachment_download_url,
    get_attachment,
    read_attachment_chunk,
    list_attachments,
    delete_unattached_file,
    create_request,
    create_multi_request,
    get_dispatch,
    list_requests,
    get_request,
    accept_request,
    submit_response,
    acknowledge_response,
    prepare_attachment_upload,
):
    mcp.tool()(tool)

for tool in (
    resources.create_hub, resources.create_channel, resources.create_artifact,
    resources.list_resources, resources.list_permissions, resources.grant_access,
    resources.revoke_access, resources.transfer_ownership, resources.list_activity,
    resources.get_channel, resources.get_channel_schema, resources.set_channel_schema, resources.publish_channel, resources.publish_channel_records,
    resources.list_channel_records, resources.get_artifact, resources.update_artifact,
):
    mcp.tool()(tool)

for tool in (bindings.bind_artifact_channel, bindings.list_artifact_bindings, bindings.approve_artifact_binding, bindings.revoke_artifact_binding, bindings.get_artifact_data):
    mcp.tool()(tool)

for tool in (get_attachment_download_urls, images.link_artifact_image, images.list_artifact_images, images.unlink_artifact_image, prepare_binary_upload, import_external_file, resources.delete_resource):
    mcp.tool()(tool)

for tool in (actions.bind_artifact_action, actions.list_artifact_actions, actions.approve_artifact_action, actions.revoke_artifact_action):
    mcp.tool()(tool)

for tool in (scripts.set_artifact_script, scripts.list_artifact_scripts, scripts.revoke_artifact_script,
             scripts.propose_artifact_script, scripts.list_artifact_script_proposals,
             scripts.approve_artifact_script_proposal, scripts.reject_artifact_script_proposal):
    mcp.tool()(tool)

# Optional, read-only provider guidance; preserve all existing tool names and order.
mcp.tool()(get_muse_widget_guidance)

# FastMCP 1.12.4 does not expose descriptor metadata in its decorator.
# Override the low-level list handler while preserving the normal tool registry.
@mcp._mcp_server.list_tools()
async def list_tools_with_file_metadata():
    tools=await mcp.list_tools()
    for tool in tools:
        if tool.name=="upload_hosted_attachment":
            tool.meta={"openai/fileParams":["file"]}
    return tools
