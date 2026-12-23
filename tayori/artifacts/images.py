"""Explicit sharing of stored raster images with artifact viewers."""
from ..resources import service as r
from ..attachments.storage import attachment_access, attachment_meta
from ..core.config import INLINE_IMAGE_TYPES

def metadata(c, artifact_id):
    return [attachment_meta(row) for row in c.execute("""SELECT a.id,a.filename,a.mime_type,a.size,a.sha256
        FROM artifact_images i JOIN attachments a ON a.id=i.attachment_id
        JOIN shared_resources s ON s.id=i.artifact_id AND s.workspace=a.workspace
        WHERE i.artifact_id=? ORDER BY a.id""",(artifact_id,))]

def link_artifact_image(artifact_id: str, attachment_id: str) -> dict:
    """Artifact owner, editor or assigner: explicitly share an uploaded raster image with all current/future artifact viewers. Editors and assigners can link their own uploads; only the owner may newly link other authorized attachments. Existing links are idempotent. Use <img data-tayori-image="ATTACHMENT_ID" alt="..."> in source. For projected attachment IDs use data-tayori-image-field with the bound scalar path; each image still requires an explicit link. No local file paths, Base64 or expiring URL in HTML."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        a=r.require(c,scope,artifact_id,actor,3,"artifact")
        row=attachment_access(c,attachment_id)
        if row["mime_type"] not in INLINE_IMAGE_TYPES: raise ValueError("Only PNG/JPEG/GIF/WebP images are supported")
        linked=c.execute("SELECT 1 FROM artifact_images WHERE artifact_id=? AND attachment_id=?",(artifact_id,attachment_id)).fetchone()
        if not linked:
            # Reading private media through a correspondence or another artifact is
            # not consent for an editor to redistribute it to a new audience.
            if a["owner"]!=actor and row["uploader"]!=actor:
                raise ValueError("Editors and assigners may link their own uploads only; ask the artifact owner to link other authorized images.")
            if c.execute("SELECT count(*) FROM artifact_images WHERE artifact_id=?",(artifact_id,)).fetchone()[0]>=8:
                raise ValueError("Artifact image limit reached")
            c.execute("INSERT INTO artifact_images VALUES (?,?)",(artifact_id,attachment_id))
            r.audit(c,a,actor,"image_linked",{"attachment_id":attachment_id})
        return attachment_meta(row)

def list_artifact_images(artifact_id: str) -> list[dict]:
    """List image IDs and metadata for an accessible artifact. Retrieve original images using get_attachment_download_urls."""
    with r.transaction() as c:
        scope,actor=r.principal(c)
        r.require(c,scope,artifact_id,actor,1,"artifact")
        return metadata(c,artifact_id)

def unlink_artifact_image(artifact_id: str, attachment_id: str) -> dict:
    """Artifact owner, editor or assigner: revoke image sharing through this artifact without deleting the original attachment."""
    with r.transaction(True) as c:
        scope,actor=r.principal(c)
        a=r.require(c,scope,artifact_id,actor,3,"artifact")
        if not c.execute("DELETE FROM artifact_images WHERE artifact_id=? AND attachment_id=?",(artifact_id,attachment_id)).rowcount:
            raise ValueError("Image not linked")
        r.audit(c,a,actor,"image_unlinked",{"attachment_id":attachment_id})
        return {"unlinked":True}
