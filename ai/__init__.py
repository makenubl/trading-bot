import logging as _logging
_logger = _logging.getLogger(__name__)

# All imports are optional — individual module failures should not break the package
try:
    from .openai_validator import AISignalValidator
except Exception as _e:
    AISignalValidator = None
    _logger.debug(f"openai_validator not available: {_e}")

try:
    from .feature_engine import FeatureEngine
except Exception as _e:
    FeatureEngine = None
    _logger.debug(f"feature_engine not available: {_e}")

try:
    from .ml_predictor import MLPredictor
except Exception as _e:
    MLPredictor = None
    _logger.debug(f"ml_predictor not available: {_e}")

try:
    from .adaptive_agent import AdaptiveAgent
except Exception as _e:
    AdaptiveAgent = None
    _logger.debug(f"adaptive_agent not available: {_e}")

try:
    from .genetic_optimizer import GeneticOptimizer
except Exception as _e:
    GeneticOptimizer = None
    _logger.debug(f"genetic_optimizer not available: {_e}")

try:
    from .sentiment import SentimentAnalyzer
except Exception as _e:
    SentimentAnalyzer = None
    _logger.debug(f"sentiment not available: {_e}")

try:
    from .ai_strategy import AIEnsembleStrategy
except Exception as _e:
    AIEnsembleStrategy = None
    _logger.debug(f"ai_strategy not available: {_e}")

try:
    from .meta_controller import MetaController, MarketRegime, detect_regime
except Exception as _e:
    MetaController = MarketRegime = detect_regime = None
    _logger.debug(f"meta_controller not available: {_e}")

# Deep RL
try:
    from .deep_rl import TradingEnvironment, ContinuousTradingEnvironment, DQNAgent, PPOAgent
except Exception as _e:
    TradingEnvironment = ContinuousTradingEnvironment = DQNAgent = PPOAgent = None
    _logger.debug(f"deep_rl not available: {_e}")

# Neural networks
try:
    from .neural import LSTMPricePredictor, CNNPatternPredictor, MultiTimeframeNeuralEnsemble
except Exception as _e:
    LSTMPricePredictor = CNNPatternPredictor = MultiTimeframeNeuralEnsemble = None
    _logger.debug(f"neural not available: {_e}")

# Scalping strategies
try:
    from .scalping_strategies import (
        GridScalper, MarketMaker, MomentumScalper, MeanReversionScalper,
        get_all_signals,
    )
except Exception as _e:
    GridScalper = MarketMaker = MomentumScalper = MeanReversionScalper = get_all_signals = None
    _logger.debug(f"scalping_strategies not available: {_e}")

try:
    from .continuous_learning_runtime import get_continuous_learning_runtime, ContinuousLearningRuntime
except Exception as _e:
    get_continuous_learning_runtime = ContinuousLearningRuntime = None
    _logger.debug(f"continuous_learning_runtime not available: {_e}")
