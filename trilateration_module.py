import numpy as np
from scipy.optimize import least_squares

# =============================================================================
# TRILATERATION METHODS
# =============================================================================

def calculate_position_weighted_least_squares(ap_positions):
    """
    Method 1: Weighted Least Squares

    Args:
        ap_positions: List of dicts with 'x', 'y', 'distance' keys
    
    Returns:
        Dict with 'x', 'y' coordinates and 'confidence' score
    """
    if len(ap_positions) < 3:
        return None
    
    # Extract coordinates and distances
    points = np.array([[ap['x'], ap['y']] for ap in ap_positions])
    distances = np.array([ap['distance'] for ap in ap_positions])
    
    # Weight based on inverse distance - closer APs are more reliable
    weights = 1.0 / (distances + 0.5)
    weights = weights / np.sum(weights)  # Normalize
    
    # Initial guess: weighted centroid of AP positions
    x0 = np.average(points, axis=0, weights=weights)
    
    # Objective function: weighted sum of squared errors
    def objective(pos):
        calculated_distances = np.sqrt(np.sum((points - pos)**2, axis=1))
        errors = calculated_distances - distances
        return weights * errors
    
    # Solve using least squares
    result = least_squares(objective, x0, loss='soft_l1')
    
    return {
        'x': float(result.x[0]),
        'y': float(result.x[1]),
        'confidence': 1.0 / (1.0 + result.cost)
    }


def calculate_position_geometric(ap_positions):
    """
    Method 2: Pure Geometric Trilateration
    
    Best for: Exactly 3 access points with good measurements
    Pros: Very fast, exact mathematical solution
    Cons: Only works with exactly 3 APs, sensitive to measurement errors
    
    Args:
        ap_positions: List of exactly 3 dicts with 'x', 'y', 'distance' keys
    
    Returns:
        Dict with 'x', 'y' coordinates and 'confidence' score
    """
    if len(ap_positions) != 3:
        # Fall back to weighted least squares if not exactly 3 APs
        return calculate_position_weighted_least_squares(ap_positions)
    
    # Extract the three access points
    p1 = np.array([ap_positions[0]['x'], ap_positions[0]['y']])
    p2 = np.array([ap_positions[1]['x'], ap_positions[1]['y']])
    p3 = np.array([ap_positions[2]['x'], ap_positions[2]['y']])
    
    r1 = ap_positions[0]['distance']
    r2 = ap_positions[1]['distance']
    r3 = ap_positions[2]['distance']
    
    # Translate coordinate system so p1 is at origin
    p2_rel = p2 - p1
    p3_rel = p3 - p1
    
    # Calculate position using analytical solution
    d = np.linalg.norm(p2_rel)
    
    # Handle edge case where APs are collinear
    if d < 0.1:
        return calculate_position_weighted_least_squares(ap_positions)
    
    # Unit vector from p1 to p2
    i = p2_rel / d
    
    # Unit vector perpendicular to i
    j_temp = p3_rel - np.dot(p3_rel, i) * i
    j_norm = np.linalg.norm(j_temp)
    
    if j_norm < 0.1:  # APs are nearly collinear
        return calculate_position_weighted_least_squares(ap_positions)
    
    j = j_temp / j_norm
    
    # Calculate x coordinate
    x = (r1**2 - r2**2 + d**2) / (2 * d)
    
    # Calculate y coordinate
    y_numerator = (r1**2 - r3**2 + np.dot(p3_rel, i)**2 - 2*x*np.dot(p3_rel, i) + np.dot(p3_rel, j)**2)
    y_denominator = 2 * np.dot(p3_rel, j)
    
    if abs(y_denominator) < 0.1:
        return calculate_position_weighted_least_squares(ap_positions)
    
    y = y_numerator / y_denominator
    
    # Translate back to absolute coordinates
    position = p1 + x * i + y * j
    
    return {
        'x': float(position[0]),
        'y': float(position[1]),
        'confidence': 1.0
    }


# =============================================================================
# POSITION FILTERING & SMOOTHING
# =============================================================================

class PositionFilter:
    """
    Method 3: Moving Average Filter
    
    """
    
    def __init__(self, window_size=5, base_method='weighted_least_squares'):
        """
        Args:
            window_size: Number of recent positions to average (default: 5)
            base_method: Underlying trilateration method to use
                        ('weighted_least_squares' or 'geometric')
        """
        self.window_size = window_size
        self.base_method = base_method
        self.positions = []
    
    def calculate_position(self, ap_positions):
        """
        Calculate position using base method, then apply smoothing.
        
        Args:
            ap_positions: List of dicts with 'x', 'y', 'distance' keys
        
        Returns:
            Smoothed position dict with 'x', 'y', 'confidence'
        """
        # Calculate position using base method
        if self.base_method == 'geometric':
            raw_position = calculate_position_geometric(ap_positions)
        else:
            raw_position = calculate_position_weighted_least_squares(ap_positions)
        
        if raw_position is None:
            return None
        
        # Add to history
        self.positions.append(raw_position)
        
        # Keep only recent positions
        if len(self.positions) > self.window_size:
            self.positions.pop(0)
        
        # Calculate weighted average
        if 'confidence' in self.positions[0]:
            weights = [p.get('confidence', 1.0) for p in self.positions]
            weights = np.array(weights)
            weights = weights / np.sum(weights)
        else:
            weights = np.ones(len(self.positions)) / len(self.positions)
        
        x_avg = sum(p['x'] * w for p, w in zip(self.positions, weights))
        y_avg = sum(p['y'] * w for p, w in zip(self.positions, weights))
        
        avg_confidence = np.mean([p.get('confidence', 1.0) for p in self.positions])
        
        return {
            'x': float(x_avg),
            'y': float(y_avg),
            'confidence': float(avg_confidence)
        }
    
    def reset(self):
        """Clear position history."""
        self.positions = []


# =============================================================================
# MAIN INTERFACE
# =============================================================================

def calculate_position(ap_positions, method='weighted_least_squares'):
    """
    Main function to calculate position using specified method.
    
    Args:
        ap_positions: List of dicts with 'x', 'y', 'distance' keys
        method: 'weighted_least_squares', 'geometric', or 'moving_average'
    
    Returns:
        Dict with 'x', 'y' coordinates and 'confidence' score
    """
    if method == 'geometric':
        return calculate_position_geometric(ap_positions)
    elif method == 'weighted_least_squares':
        return calculate_position_weighted_least_squares(ap_positions)
    else:
        # Default to weighted least squares if unknown provided
        return calculate_position_weighted_least_squares(ap_positions)


# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

def filter_outliers(ap_positions, max_distance=50.0):
    """
    Filter out access points with unrealistic distance measurements.
    
    Args:
        ap_positions: List of dicts with 'x', 'y', 'distance' keys
        max_distance: Maximum reasonable distance in meters
    
    Returns:
        Filtered list of ap_positions
    """
    return [ap for ap in ap_positions if ap['distance'] <= max_distance]


def weighted_average_position(positions, weights=None):
    """
    Calculate weighted average of multiple position measurements.
    
    Args:
        positions: List of position dicts with 'x', 'y' keys
        weights: Optional list of weights (e.g., confidence scores)
    
    Returns:
        Dict with averaged 'x', 'y' coordinates
    """
    if not positions:
        return None
    
    if weights is None:
        weights = np.ones(len(positions))
    
    weights = np.array(weights)
    weights = weights / np.sum(weights)
    
    x_avg = sum(p['x'] * w for p, w in zip(positions, weights))
    y_avg = sum(p['y'] * w for p, w in zip(positions, weights))
    
    return {'x': float(x_avg), 'y': float(y_avg)}
