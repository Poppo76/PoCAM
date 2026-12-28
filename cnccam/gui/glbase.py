"""3D-fönstret som banorna och simuleringen ritas i."""
import pyqtgraph.opengl as gl
from OpenGL import GL


class GLView(gl.GLViewWidget):
    """GLViewWidget som börjar varje bild utan gamla OpenGL-fel.

    Qt och vissa drivrutiner (bland andra Qt:s programvaru-OpenGL på Windows) kan
    lämna ett fel efter sig när fönstret görs i ordning. PyOpenGL skyller det på
    vårt första anrop, och då ritades ingenting."""

    def paintGL(self):
        for _ in range(16):
            if GL.glGetError() == GL.GL_NO_ERROR:
                break
        super().paintGL()
