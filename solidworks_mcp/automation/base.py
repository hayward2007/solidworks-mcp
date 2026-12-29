"""
SolidWorks Automation Base
--------------------------
Core automation class with connection management and utility methods.
"""

import os
import time
import logging
import subprocess
import datetime
import traceback
import types
from typing import Optional, Dict, Any, Tuple

# COM imports
import win32com.client
import pythoncom

from .. import com
from ..constants import SwErrors, SwPlanes, SwDocumentTypes, SwViews
from ..config import get_config
from ..utils import UnitConverter, find_solidworks, find_template

logger = logging.getLogger(__name__)


class SolidWorksAutomation:
    """
    Core SolidWorks automation class
    
    Handles connection management, document operations, and provides
    utility methods for all automation tasks.
    """
    
    def __init__(self):
        """Initialize automation instance"""
        com.draw_exactly()
        self._sw_app = None
        self._connected = False
        self._config = get_config()
        self._units = UnitConverter(self._config.default_unit)
        self._sw_exe_path = None
        
        logger.info("SolidWorksAutomation initialized")
    
    # ========================================================================
    # Properties
    # ========================================================================
    
    @property
    def is_connected(self) -> bool:
        """Check if connected to SolidWorks"""
        if not self._connected or self._sw_app is None:
            return False
        
        try:
            # Test connection by accessing a property
            _ = self._sw_app.RevisionNumber
            return True
        except:
            try:
                # Some versions use method instead of property
                _ = self._sw_app.RevisionNumber()
                return True
            except:
                self._connected = False
                self._sw_app = None
                return False
    
    @property
    def units(self) -> UnitConverter:
        """Get unit converter"""
        return self._units
    
    @property
    def app(self):
        """Get SolidWorks application object"""
        return self._sw_app
    
    # ========================================================================
    # Result Helper
    # ========================================================================
    
    def _result(self, success: bool, message: str,
                error_code: SwErrors = SwErrors.swSuccess,
                data: Optional[Dict] = None) -> Dict:
        """
        Create standardized result dictionary
        
        Args:
            success: Operation success status
            message: Human-readable message
            error_code: Error code enum
            data: Optional additional data
        
        Returns:
            Standardized result dictionary
        """
        result = {
            "success": success,
            "message": message,
            "error_code": int(error_code),
            "error_name": error_code.name,
            "timestamp": datetime.datetime.now().isoformat()
        }
        if data:
            result["data"] = data
        return result
    
    # ========================================================================
    # Connection Methods
    # ========================================================================
    
    def _attach(self) -> bool:
        """
        Connect to a SolidWorks that is already running; never starts one
        
        Dispatch("SldWorks.Application") would start it as an automation server (SLDWORKS.exe -Embedding):
        a second, hidden SolidWorks, reported to come up as Standard where the user's own start gives Premium.
        """
        try:
            pythoncom.CoInitialize()
            app = win32com.client.GetActiveObject("SldWorks.Application")
            app.Visible = True
        except Exception as e:
            logger.debug(f"No running SolidWorks: {e}")
            return False
        self._sw_app, self._connected = app, True
        return True
    
    def _starting(self) -> bool:
        """Whether SolidWorks was started by hand or by another program and is not ready yet"""
        try:
            query = "SELECT CommandLine FROM Win32_Process WHERE Name = 'SLDWORKS.exe'"
            lines = [str(p.CommandLine or "") for p in win32com.client.GetObject("winmgmts:").ExecQuery(query)]
        except Exception as e:
            logger.debug(f"Process list not available: {e}")
            return False
        return any("-embedding" not in line.lower() for line in lines)
    
    def _launch(self) -> None:
        """
        Start SolidWorks the way a double click does, through the Windows shell
        
        It then has the user's own licence, settings and add-ins, and it stays open when this server ends.
        """
        logger.info(f"Launching SolidWorks: {self._sw_exe_path}")
        subprocess.Popen(["explorer.exe", self._sw_exe_path], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    
    def _wait_until_ready(self, seconds: float) -> bool:
        """Wait until SolidWorks answers and has finished starting"""
        end = time.time() + seconds
        while True:
            if self._attach():
                try:
                    if com.val(self._sw_app, "StartupProcessCompleted"):
                        return True
                except Exception as e:                    # busy, or closed again
                    logger.debug(f"Not ready: {e}")
            if time.time() >= end:
                return False
            time.sleep(self._config.connection_retry_interval)
    
    def connect(self) -> Dict:
        """
        Connect to SolidWorks - launches if not running
        
        Returns:
            Result dictionary with connection status
        """
        try:
            logger.info("=== Connecting to SolidWorks ===")
            started, launched = time.time(), False
            
            if not self._attach():
                if self._sw_exe_path is None:
                    self._sw_exe_path = self._config.exe_path if self._config.exe_path != "auto" else find_solidworks()
                if not self._sw_exe_path or not os.path.exists(self._sw_exe_path):
                    return self._result(False,
                        "SolidWorks not found. Set exe_path in config or install SolidWorks.",
                        SwErrors.swSolidWorksNotFound)
                if not self._starting():
                    self._launch()
                    launched = True
            
            max_wait = self._config.startup_timeout
            if not self._wait_until_ready(max_wait):
                self._sw_app, self._connected = None, False
                return self._result(False,
                    f"SolidWorks did not finish starting within {max_wait}s. Close any dialogs (license, update) and try again.",
                    SwErrors.swConnectionError)
            
            version, edition = str(com.val(self._sw_app, "RevisionNumber")), self._edition()
            data = {"version": version, "edition": edition, "launched": launched}
            text = f"SOLIDWORKS {edition} {version}".replace("  ", " ")
            if launched:
                data["startup_time"] = int(time.time() - started)
                text += f" (started in {data['startup_time']}s)"
            logger.info(f"Connected to {text}")
            return self._result(True, f"Connected to {text}", SwErrors.swSuccess, data)
            
        except Exception as e:
            logger.error(f"Connection error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Connection error: {e}",
                              SwErrors.swConnectionError)
    
    def _edition(self) -> str:
        """Edition of the licence in use (swLicenseType_e), empty when unknown"""
        names = {0: "Standard", 5: "Office", 6: "Professional", 7: "Premium", 9: "Ultimate"}
        try:
            return names.get(int(com.val(self._sw_app, "GetCurrentLicenseType")), "")
        except Exception:
            return ""
    
    def disconnect(self) -> Dict:
        """
        Disconnect from SolidWorks (does not close SolidWorks)
        
        Returns:
            Result dictionary
        """
        self._sw_app = None
        self._connected = False
        logger.info("Disconnected from SolidWorks")
        return self._result(True, "Disconnected from SolidWorks")
    
    # ========================================================================
    # Document Methods
    # ========================================================================
    
    def get_active_doc(self) -> Tuple[Any, Optional[Dict]]:
        """
        Get active document with auto-connect
        
        Returns:
            Tuple of (document, error_result)
            - If successful: (document, None)
            - If failed: (None, error_dict)
        """
        if not self.is_connected:
            result = self.connect()
            if not result["success"]:
                return None, result
        
        doc = self._sw_app.ActiveDoc
        if doc is None:
            return None, self._result(False,
                "No document open. Use create_new_part first.",
                SwErrors.swNoActiveDocument)
        
        return doc, None
    
    def _get_doc_title(self, doc) -> str:
        """Get document title (handles property/method difference)"""
        try:
            title = doc.GetTitle
            if callable(title):
                return title()
            return title
        except:
            return "Unknown"
    
    def _get_doc_path(self, doc) -> str:
        """Get document path (handles property/method difference)"""
        try:
            path = doc.GetPathName
            if callable(path):
                return path()
            return path
        except:
            return ""

    @staticmethod
    def _com_value(obj, name: str):
        """
        Read a zero-argument COM member (GetType, GetNext, GetFirstDocument, ...).

        With late binding (seen on SolidWorks 2025) pywin32 runs such members as
        soon as they are accessed and hands back the result, so adding "()" fails:
        "member not found" when the result is a COM object, "'int' object is not
        callable" when it is a number. With type information they come back as
        methods instead, so call them only in that case.
        """
        member = getattr(obj, name)
        return member() if isinstance(member, types.MethodType) else member

    def _default_plane_name(self, doc, plane_name: str) -> Optional[str]:
        """
        Actual (possibly localized) name of a default plane, e.g. "정면" for
        "Front Plane" in Korean SolidWorks. Plane names follow the UI language,
        but the three default planes are always the first reference planes in
        the feature tree, in Front, Top, Right order.
        """
        order = [SwPlanes.FRONT, SwPlanes.TOP, SwPlanes.RIGHT]
        if plane_name not in order:
            return None
        planes = []
        feat = self._com_value(doc, "FirstFeature")
        while feat is not None and len(planes) < 3:
            if self._com_value(feat, "GetTypeName2") == "RefPlane":
                planes.append(feat.Name)
            feat = self._com_value(feat, "GetNextFeature")
        index = order.index(plane_name)
        return planes[index] if index < len(planes) else None
