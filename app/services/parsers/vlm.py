from __future__ import annotations
import base64
import io
import os
import time
from typing import Optional, List, Any, Dict
from openai import OpenAI
import fitz  # PyMuPDF
from PIL import Image

from core.config import settings
from ..manifests import CanonicalManifest, CanonicalArtifact, new_artifact_id

class VlmParserAdapter:
    """
    Uses a local Vision Language Model (e.g., Qwen2-VL) to transcribe documents.
    Treats every page as an image and asks the VLM to "read" it into Markdown.
    """

    def __init__(self):
        self.enabled = bool(settings.vlm_base_url)
        self.client = None
        if self.enabled:
            try:
                self.client = OpenAI(
                    base_url=settings.vlm_base_url,
                    api_key="EMPTY",  # vLLM usually ignores this or requires "EMPTY"
                )
            except Exception:
                self.enabled = False

    def parse(
        self,
        file_path: str,
        mime: str,
        *,
        parse_method: str = "auto",
        prefer: Optional[str] = None,
    ) -> Optional[CanonicalManifest]:
        
        # Only run if explicitly requested or if it's the preferred method
        # 'parse_method' from config can be 'vlm'
        is_target = (parse_method == "vlm") or (prefer == "vlm")
        if not self.enabled or not is_target:
            return None

        # Only handle PDFs and Images for now
        if not ("pdf" in mime or mime.startswith("image/")):
            return None

        try:
            pages_content = []
            if mime.startswith("image/"):
                # Single image
                text = self._process_image(file_path)
                pages_content.append(text)
            else:
                # PDF
                pages_content = self._process_pdf(file_path)

            # Stitch results
            full_markdown = "\n\n".join(pages_content)
            
            # Convert to HTML
            # We use a simple wrap here, but ideally we'd use a markdown lib
            # The NormalizationService will re-process this HTML to extract artifacts if we just provide HTML
            # But we can also generate artifacts directly.
            
            # Let's generate a simple manifest with one artifact per page to preserve page numbers
            artifacts = []
            html_parts = []
            
            for i, page_md in enumerate(pages_content):
                page_num = i + 1
                art = CanonicalArtifact(
                    artifact_id=new_artifact_id("vlm"),
                    type="markdown",
                    text=page_md,
                    page_idx=page_num,
                    metadata={"source": "vlm_vision"}
                )
                artifacts.append(art)
                
                # Render to HTML
                # Use a basic markdown-to-html converter if available, else pre-wrap
                try:
                    import markdown
                    page_html = markdown.markdown(page_md, extensions=['extra', 'tables'])
                except ImportError:
                    import html
                    page_html = f"<pre>{html.escape(page_md)}</pre>"
                
                html_parts.append(f"<section data-page='{page_num}'>{page_html}</section>")

            final_html = f"<!doctype html><html><body>{''.join(html_parts)}</body></html>"

            return CanonicalManifest(
                html=final_html,
                tool_name="vlm-local",
                tool_version=settings.vlm_model,
                page_count=len(pages_content),
                ocr_pages=len(pages_content), # All pages are "OCR'd" by VLM
                artifacts=artifacts,
                warnings=[],
                stats={"method": "vlm_vision"}
            )

        except Exception as e:
            # If VLM fails, return None so the manager falls back to standard parsers
            print(f"VLM Parse failed: {e}")
            return None

    def _process_image(self, image_path: str) -> str:
        # Encode
        with open(image_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("utf-8")
        return self._call_vlm(b64)

    def _process_pdf(self, pdf_path: str) -> List[str]:
        doc = fitz.open(pdf_path)
        results = []
        for page in doc:
            # Render to image (300 DPI equivalent usually good for VLM)
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2))
            # Convert to PNG in memory
            import io
            buf = io.BytesIO(pix.tobytes("png"))
            b64 = base64.b64encode(buf.getvalue()).decode("utf-8")
            results.append(self._call_vlm(b64))
        return results

    def _call_vlm(self, b64_image: str) -> str:
        prompt = (
            "You are a professional document digitization specialist. "
            "Transcribe the content of this image into clean, structured Markdown. "
            "Represent all tables using standard Markdown table syntax. "
            "Do not describe the image. Do not include conversational filler like 'Here is the text'. "
            "Output ONLY the markdown content."
        )
        
        try:
            # Qwen2-VL / OpenAI-compatible vision format
            response = self.client.chat.completions.create(
                model=settings.vlm_model,
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/png;base64,{b64_image}"
                                },
                            },
                        ],
                    }
                ],
                max_tokens=2048,
            )
            return response.choices[0].message.content or ""
        except Exception as e:
            # Fallback or re-raise?
            # Re-raising allows the adapter to fail gracefully and trigger fallback in the manager
            raise e
