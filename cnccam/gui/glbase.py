"""3D-fönstret som banorna och simuleringen ritas i."""
import pyqtgraph.opengl as gl


class GLView(gl.GLViewWidget):
    """GLViewWidget som börjar varje bild utan gamla OpenGL-fel.

    Qt och vissa drivrutiner (bland andra Qt:s programvaru-OpenGL på Windows) kan
    lämna ett fel efter sig när fönstret görs i ordning. PyOpenGL skyller det på
    vårt första anrop, och då ritades ingenting."""

    def paintGL(self):
        f = self.context().functions()       # Qt:s egen: PyOpenGL:s kastar felet direkt
        for _ in range(16):
            if f.glGetError() == 0:
                break
        super().paintGL()
