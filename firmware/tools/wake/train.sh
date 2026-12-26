. v/bin/activate; export TF_CPP_MIN_LOG_LEVEL=3

[ -e feat/neg/testing/w_mmap ] || python feat.py || exit 1
python - <<'P'
import yaml
def f(d,s,t,tr,p=1.0): return dict(features_dir=d,sampling_weight=s,penalty_weight=p,truth=t,truncation_strategy=tr,type="mmap")
yaml.dump(dict(window_step_ms=10,train_dir="model2",features=[f("feat/pos",2.,True,"truncate_start"),f("feat/neg",3.,False,"truncate_start"),f("neg/speech",10.,False,"random"),f("neg/dinner_party",8.,False,"random"),f("neg/no_speech",5.,False,"random"),f("neg/ambient_small",0.,False,"split")],
 training_steps=[12000,10000,8000],positive_class_weight=[1,1,1],negative_class_weight=[20,25,30],learning_rates=[.001,.0003,.0001],batch_size=128,
 time_mask_max_size=[5,5,5],time_mask_count=[1,1,1],freq_mask_max_size=[3,3,3],freq_mask_count=[1,1,1],eval_step_interval=500,clip_duration_ms=1500,target_minimization=1.0,minimization_metric="ambient_false_positives_per_hour",maximization_metric="average_viable_recall"),open("p.yaml","w"))
P
python -u -m microwakeword.model_train_eval --training_config=p.yaml --train 1 --restore_checkpoint 1 --test_tf_nonstreaming 0 --test_tflite_nonstreaming 0 --test_tflite_nonstreaming_quantized 0 --test_tflite_streaming 0 --test_tflite_streaming_quantized 1 --use_weights best_weights mixednet --pointwise_filters "64,64,64,64" --repeat_in_block "1,1,1,1" --mixconv_kernel_sizes '[5],[7,11],[9,15],[23]' --residual_connection "0,0,0,0" --first_conv_filters 32 --first_conv_kernel_size 5 --stride 3
echo EXIT $?
